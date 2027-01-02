package plugin

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// gitFileURL is a bare repository's git+file:// URL, as a plugin spec.
func gitFileURL(bare string) string {
	u := "git+file://" + filepath.ToSlash(bare)
	if !strings.HasPrefix(u, "git+file:///") {
		u = "git+file:///" + strings.TrimPrefix(u, "git+file://")
	}
	return u
}

// realBunSandbox is a HOME of the test's own where bun is the one on PATH,
// not the fake: how bun resolves a git spec (through the clone of the
// repository it keeps in its install cache) is the one thing the fake
// can't stand in for.
func realBunSandbox(t *testing.T) {
	t.Helper()
	if _, err := exec.LookPath("git"); err != nil {
		t.Skip("no git on PATH")
	}
	bun, err := exec.LookPath("bun")
	if err != nil {
		t.Skip("no bun on PATH")
	}
	dir := t.TempDir()
	t.Setenv("HOME", dir)
	t.Setenv("USERPROFILE", dir)
	t.Setenv("XDG_CONFIG_HOME", filepath.Join(dir, "config"))
	t.Setenv("XDG_CACHE_HOME", filepath.Join(dir, "cache"))
	t.Setenv("MAGPIE_BUN", bun) // never downloaded
	t.Cleanup(Settle)
	forgetHeads()
}

// repoHead is the commit the repository's main is at now.
func repoHead(t *testing.T, repo gitRepo) string {
	t.Helper()
	out, err := exec.Command("git", "--git-dir", repo.bare, "rev-parse", "main").Output()
	if err != nil {
		t.Fatal(err)
	}
	return strings.TrimSpace(string(out))
}

// A plugin added from a git URL that names no commit or tag stayed at the
// commit of its first install: bun resolves the spec's branch through the
// clone of the repository in its install cache, whose refs stay at what
// they were when bun cloned it first, so an update (and an uninstall
// followed by an add again) said it had installed while node_modules kept
// the old commit (#2954). Fetched before bun resolves, the clone's refs
// name the commit the repository is at now.
func TestGitUpdateInstallsTheBranchsCommitNow(t *testing.T) {
	realBunSandbox(t)
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	repo := newGitRepo(t, filepath.Join(t.TempDir(), "repo.git"))
	spec := gitFileURL(repo.bare)
	if _, err := Add(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if v := Installed(spec); v != "1.0.0" {
		t.Fatalf("installed %s, want 1.0.0", v)
	}
	repo.release("2.0.0")
	if err := Update(ctx); err != nil {
		t.Fatalf("update: %v", err)
	}
	if v := Installed(spec); v != "2.0.0" {
		t.Fatalf("the update said it is done, the plugin is still at %s, want 2.0.0", v)
	}
	if c := GitCommit(spec); !SameCommit(c, repoHead(t, repo)) {
		t.Fatalf("installed commit %s, want the repository's %s", c, repoHead(t, repo))
	}

	// an uninstall followed by an add again resolved the old commit just
	// the same (#2954); it resolves the branch's commit now
	repo.release("3.0.0")
	if err := Remove(ctx, "my-oc-plugin"); err != nil {
		t.Fatal(err)
	}
	if _, err := Add(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if v := Installed(spec); v != "3.0.0" {
		t.Fatalf("installed again: %s, want 3.0.0", v)
	}
}

// An update that left the plugin at the commit it was at, though the
// repository's check had said there was a newer one, is not reported as
// done: bun resolving a branch through a stale cache has done exactly
// that, and exited 0 (#2954). The fake bun stands in for that bun: its
// update keeps the commit the lock has.
func TestGitUpdateSaysWhenItDidnt(t *testing.T) {
	github, _ := gitSandbox(t)
	t.Setenv("MAGPIE_FAKE_BUN_STUCK", "1")
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	repo := newGitRepo(t, filepath.Join(github, "owner", "repo.git"))
	const spec = "github:owner/repo"
	if _, err := Add(ctx, spec); err != nil {
		t.Fatal(err)
	}
	repo.release("2.0.0")
	// the page's check asked the repository and found the new commit, as
	// it does before an update is offered
	if h, err := GitHead(ctx, spec, true); err != nil || h == "" {
		t.Fatalf("GitHead = %q, %v", h, err)
	}
	if err := Update(ctx); err == nil {
		t.Fatal("the update said it is done, though the plugin is still at the commit it was at")
	}
}

// An --offline update of a git plugin is put in from the fetch the install
// made: Bun 1.5.0 resolves a branch literal of package.json from the
// network even with --offline, so a run without the commit pinned in
// plugins/package.json and plugins/bun.lock said "is not in the cache" and
// every update was made online again, holding installMu. The pinning is
// what the fetchFirst's wanted is for: the update installs the commit the
// fetch put in the cache, and the branch literal goes back after it. The
// fake bun stands in for Bun 1.5.0's offline refusal
// ($MAGPIE_FAKE_BUN_OFFLINE_GIT).
func TestGitUpdateOfflineInstallsTheFetchedCommit(t *testing.T) {
	github, log := gitSandbox(t)
	t.Setenv("MAGPIE_FAKE_BUN_OFFLINE_GIT", "1")
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	repo := newGitRepo(t, filepath.Join(github, "owner", "repo.git"))
	const spec = "github:owner/repo"
	if _, err := Add(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if v := Installed(spec); v != "1.0.0" {
		t.Fatalf("installed %s, want 1.0.0", v)
	}
	repo.release("2.0.0")
	if h, err := GitHead(ctx, spec, true); err != nil || h == "" {
		t.Fatalf("GitHead = %q, %v", h, err)
	}
	if err := Update(ctx); err != nil {
		t.Fatalf("update: %v", err)
	}
	if v := Installed(spec); v != "2.0.0" {
		t.Fatalf("the offline update left the plugin at %s, want 2.0.0", v)
	}
	// the branch literal is back, so the next update still resolves it
	b, err := os.ReadFile(filepath.Join(Dir(), "package.json"))
	if err != nil {
		t.Fatal(err)
	}
	var pj struct {
		Dependencies map[string]string `json:"dependencies"`
	}
	if json.Unmarshal(b, &pj) != nil || pj.Dependencies["my-oc-plugin"] != spec {
		t.Fatalf("package.json keeps %q, want the spec %s", pj.Dependencies["my-oc-plugin"], spec)
	}
	// and the same in the lock's two halves: the workspaces spec is what the
	// next update resolves, and the packages entry is what this one installed
	if l, r := lockSays(t, "my-oc-plugin"); l != spec || !SameCommit(r, GitCommit(spec)) {
		t.Fatalf("bun.lock says %q at %q, want the spec at the commit installed (%s)",
			l, r, GitCommit(spec))
	}
	if _, err := os.Stat(pinJournalPath()); !os.IsNotExist(err) {
		t.Fatalf("an update that finished left its transaction on record: %v", err)
	}
	// a second update moves it again: pinning the fetched commit for the run
	// and putting the branch back didn't freeze the plugin at 2.0.0
	repo.release("3.0.0")
	forgetHeads()
	if err := Update(ctx); err != nil {
		t.Fatalf("second update: %v", err)
	}
	if v := Installed(spec); v != "3.0.0" {
		t.Fatalf("the plugin froze at %s after a second update, want 3.0.0", v)
	}
	if l, r := lockSays(t, "my-oc-plugin"); l != spec || !SameCommit(r, GitCommit(spec)) {
		t.Fatalf("bun.lock after the second update says %q at %q, want the spec at %s",
			l, r, GitCommit(spec))
	}
	// the update ran offline, and no online update was made
	runs := bunRuns(t, os.Getenv("HOME"))
	offline, online := 0, 0
	for _, r := range runs {
		switch {
		case strings.HasPrefix(r, "update --ignore-scripts --offline"):
			offline++
		case strings.HasPrefix(r, "update --ignore-scripts"):
			online++
		}
	}
	if offline == 0 {
		t.Fatalf("no offline update ran:\n%s", strings.Join(runs, "\n"))
	}
	if online != 0 {
		t.Fatalf("an online update was made after %d offline ones:\n%s", offline, log)
	}
}

// A magpie stopped between the pin and the undo — killed, crashed, out of
// power, so its defer never ran — leaves plugins/package.json and
// plugins/bun.lock naming the commit. That leftover is the one thing this
// change may not do: a spec that names a commit reads back as one the user
// fixed on purpose, and an update never asks the branch anything about it, so
// the plugin would sit at that commit through every update after it. The
// journal is what the next update undoes it by, and undoes it *before* the
// specs are read, so that same update installs what the repository is at now.
func TestGitUpdateUndoesALeftoverPin(t *testing.T) {
	github, _ := gitSandbox(t)
	t.Setenv("MAGPIE_FAKE_BUN_OFFLINE_GIT", "1")
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	repo := newGitRepo(t, filepath.Join(github, "owner", "repo.git"))
	const spec = "github:owner/repo"
	if _, err := Add(ctx, spec); err != nil {
		t.Fatal(err)
	}
	repo.release("2.0.0")
	forgetHeads()
	if err := Update(ctx); err != nil {
		t.Fatalf("update: %v", err)
	}
	if v := Installed(spec); v != "2.0.0" {
		t.Fatalf("installed %s, want 2.0.0 before the leftover is made", v)
	}

	// the transaction of a run that will not come back, made by the function
	// that makes it, so it is exactly what a killed magpie leaves
	w := &wanted{
		name:      "my-oc-plugin",
		commit:    GitCommit(spec),
		lockEntry: fetchedEntry("my-oc-plugin", lockPackages(t)),
	}
	if w.commit == "" || w.lockEntry == "" {
		t.Fatalf("the update left nothing to pin by: %+v", w)
	}
	finish := pinIt(t, w)
	_ = finish // and never called
	if b, err := os.ReadFile(filepath.Join(Dir(), "package.json")); err != nil ||
		!strings.Contains(string(b), "#"+w.commit) {
		t.Fatalf("the leftover isn't a pinned package.json: %s (%v)", b, err)
	}
	if _, err := os.Stat(pinJournalPath()); err != nil {
		t.Fatalf("the leftover has no journal to undo it by: %v", err)
	}

	// the repository moves, and the update after the restart follows it
	repo.release("3.0.0")
	forgetHeads()
	if err := Update(ctx); err != nil {
		t.Fatalf("update over a leftover pin: %v", err)
	}
	if v := Installed(spec); v != "3.0.0" {
		t.Fatalf("the plugin is frozen at %s by a pin no one asked for, want 3.0.0", v)
	}
	b, err := os.ReadFile(filepath.Join(Dir(), "package.json"))
	if err != nil {
		t.Fatal(err)
	}
	var pj struct {
		Dependencies map[string]string `json:"dependencies"`
	}
	if json.Unmarshal(b, &pj) != nil || pj.Dependencies["my-oc-plugin"] != spec {
		t.Fatalf("package.json keeps %q after the recovery, want the branch spec %s", pj.Dependencies["my-oc-plugin"], spec)
	}
	lock := string(mustRead(t, filepath.Join(Dir(), "bun.lock")))
	if !strings.Contains(lock, `"my-oc-plugin": "`+spec+`"`) {
		t.Fatalf("bun.lock's workspaces kept the leftover pin:\n%s", lock)
	}
	if !strings.Contains(lock, "#"+GitCommit(spec)) {
		t.Fatalf("bun.lock's packages entry isn't at what the run installed:\n%s", lock)
	}
	if _, err := os.Stat(pinJournalPath()); !os.IsNotExist(err) {
		t.Fatalf("the journal of a recovered transaction stands: %v", err)
	}
}

// The other half of the transaction: where a leftover pin can't be undone, no
// Bun command runs at all — not the offline one, and not the online retry a cache
// miss would otherwise reach. Both read the same pinned files, and both would
// report the plugin updated while it stays at the commit of a run that ended; so
// an unfinished transaction stops the command rather than being routed around as
// "offline didn't work, ask again online".
func TestGitUpdateStopsForAnUnrecoverablePin(t *testing.T) {
	github, _ := gitSandbox(t)
	t.Setenv("MAGPIE_FAKE_BUN_OFFLINE_GIT", "1")
	if os.Geteuid() == 0 {
		t.Skip("run as root, where a folder's mode doesn't make it unwritable")
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	repo := newGitRepo(t, filepath.Join(github, "owner", "repo.git"))
	const spec = "github:owner/repo"
	if _, err := Add(ctx, spec); err != nil {
		t.Fatal(err)
	}
	repo.release("2.0.0")
	forgetHeads()
	if err := Update(ctx); err != nil {
		t.Fatalf("update: %v", err)
	}
	if v := Installed(spec); v != "2.0.0" {
		t.Fatalf("installed %s, want 2.0.0", v)
	}

	// the transaction of a run that will not come back to undo it
	w := &wanted{
		name:      "my-oc-plugin",
		commit:    GitCommit(spec),
		lockEntry: fetchedEntry("my-oc-plugin", lockPackages(t)),
	}
	pinIt(t, w)
	if _, err := os.Stat(pinJournalPath()); err != nil {
		t.Fatalf("nothing to stop on: %v", err)
	}

	// and no way to undo it: plugins/ takes no writes
	bun, err := Bun(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(Dir(), 0o500); err != nil {
		t.Fatal(err)
	}
	asked := len(bunRuns(t, os.Getenv("HOME")))
	runCtx := context.WithValue(context.Background(), wantedKey{}, w)
	out, err := runBun(runCtx, bun, "update", "--ignore-scripts", w.name)
	asked = len(bunRuns(t, os.Getenv("HOME"))) - asked
	if cerr := os.Chmod(Dir(), 0o700); cerr != nil {
		t.Fatal(cerr)
	}
	if err == nil {
		t.Fatalf("the update ran over an undone pin, and said nothing: %s", out)
	}
	if !strings.Contains(err.Error(), "still pinned") {
		t.Fatalf("it stopped for something else than the pin: %v", err)
	}
	if asked != 0 {
		t.Fatalf("bun was run %d time(s) over an unfinished transaction", asked)
	}
	// the stop is a stop, not a cache miss dressed up as one: runBun gave its
	// command's own output back empty rather than sending the online retry
	if len(out) != 0 {
		t.Fatalf("a command ran after all: %s", out)
	}

	// and once there's a way to write, the journal that held the stop is what
	// takes the pin back and lets the update through
	if _, err := runBun(runCtx, bun, "update", "--ignore-scripts", w.name); err != nil {
		t.Fatalf("the update after plugins/ could be written again: %v", err)
	}
	if _, err := os.Stat(pinJournalPath()); !os.IsNotExist(err) {
		t.Fatalf("the journal of a finished transaction stands: %v", err)
	}
	b, err := os.ReadFile(filepath.Join(Dir(), "package.json"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(b), `"`+w.name+`": "`+spec+`"`) {
		t.Fatalf("package.json still doesn't say the branch:\n%s", b)
	}
}

// lockPackages is plugins/bun.lock's packages part, which is where an entry
// is looked for.
func lockPackages(t *testing.T) string {
	t.Helper()
	_, rest, ok := packagesAt(string(mustRead(t, filepath.Join(Dir(), "bun.lock"))))
	if !ok {
		t.Fatal("plugins/bun.lock has no packages map")
	}
	return rest
}

func mustRead(t *testing.T, path string) []byte {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

// The offline pinning of a first install leaves the spec: a plugin added
// while its registry says nothing is installed from the fetch's cache, and
// its spec is kept as it was given, so later updates resolve the branch.
func TestGitInstallOfflineKeepsTheSpec(t *testing.T) {
	github, _ := gitSandbox(t)
	t.Setenv("MAGPIE_FAKE_BUN_OFFLINE_GIT", "1")
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	newGitRepo(t, filepath.Join(github, "owner", "repo.git"))
	// plugins/ as an install finds it with other plugins in: a package.json
	// and a bun.lock without the one being added
	if err := os.MkdirAll(Dir(), 0o755); err != nil {
		t.Fatal(err)
	}
	write := func(p, b string) {
		if err := os.WriteFile(filepath.Join(Dir(), p), []byte(b), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write("package.json", "{\n  \"name\": \"magpie-plugins\",\n  \"private\": true\n}\n")
	write("bun.lock", "{\n  \"lockfileVersion\": 2,\n  \"configVersion\": 1,\n  \"workspaces\": {\n    \"\": {\n      \"name\": \"magpie-plugins\",\n      \"dependencies\": {},\n    },\n  },\n  \"packages\": {\n  }\n}\n")
	const spec = "github:owner/repo"
	if _, err := Add(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if v := Installed(spec); v != "1.0.0" {
		t.Fatalf("installed %s, want 1.0.0", v)
	}
	b, err := os.ReadFile(filepath.Join(Dir(), "package.json"))
	if err != nil {
		t.Fatal(err)
	}
	var pj struct {
		Dependencies map[string]string `json:"dependencies"`
	}
	if json.Unmarshal(b, &pj) != nil || pj.Dependencies["my-oc-plugin"] != spec {
		t.Fatalf("package.json keeps %q, want the spec %s", pj.Dependencies["my-oc-plugin"], spec)
	}
	if c := GitCommit(spec); c == "" {
		t.Fatal("no commit was recorded for the plugin")
	}
}

// A plugin whose spec names the commit to install keeps it: nothing is
// re-resolved for one, and an update moves everything but its pin (#2954).
func TestGitUpdateKeepsACommitPin(t *testing.T) {
	realBunSandbox(t)
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	repo := newGitRepo(t, filepath.Join(t.TempDir(), "repo.git"))
	pin := repoHead(t, repo)
	spec := gitFileURL(repo.bare) + "#" + pin
	if _, err := Add(ctx, spec); err != nil {
		t.Fatal(err)
	}
	if v := Installed(spec); v != "1.0.0" {
		t.Fatalf("installed %s, want 1.0.0", v)
	}
	repo.release("2.0.0")
	// The branch moved on, but this plugin is fixed at its commit: the
	// check says so, and never calls that commit the repository's newest.
	if _, err := CheckUpdates(ctx); err != nil {
		t.Fatal(err)
	}
	if w := PendingUpdates().Waiting; len(w) != 0 {
		t.Fatalf("a commit-pinned plugin waits for an update: %+v", w)
	}
	cs := CheckNow(ctx).Plugins
	if len(cs) != 1 || cs[0].Status != "pinned" || cs[0].Pin != pin || cs[0].Head != "" {
		t.Fatalf("Check of a commit-pinned plugin: %+v, want pinned to %s with no branch head", cs, pin)
	}
	if h := GitHeads(ctx)[spec]; h != "" {
		t.Fatalf("GitHeads calls the pin %s a repository head", h)
	}
	if err := Update(ctx); err != nil {
		t.Fatalf("update: %v", err)
	}
	if v := Installed(spec); v != "1.0.0" {
		t.Fatalf("a commit-pinned plugin moved to %s", v)
	}
	if c := GitCommit(spec); !SameCommit(c, pin) {
		t.Fatalf("a commit-pinned plugin is at %s, want its pin %s", c, pin)
	}
	if b, err := os.ReadFile(filepath.Join(Dir(), "bun.lock")); err != nil || !strings.Contains(string(b), "#"+pin) {
		t.Fatalf("bun.lock no longer pins %s: %v", pin, err)
	}
}

func TestRefFixed(t *testing.T) {
	for spec, want := range map[string]bool{
		"github:owner/repo":                                                 false,
		"github:owner/repo#main":                                            false,
		"github:owner/repo#v1.2.0":                                          false,
		"git+https://host/x/y.git":                                          false,
		"git+https://host/x/y.git#semver:>=1.0":                             false,
		"git+file:///tmp/repo.git#MAIN":                                     false,
		"git+https://host/x/y.git#8c49a23":                                  true,
		"git+https://host/x/y.git#8c49a230beef":                             true,
		"git+file:///tmp/repo.git#75068205e8ef0d146deef13b1ca6cf80e6432ab0": true,
	} {
		if got := refFixed(spec); got != want {
			t.Errorf("refFixed(%q) = %v, want %v", spec, got, want)
		}
	}
}

func TestGitPin(t *testing.T) {
	for spec, want := range map[string]string{
		"github:owner/repo":                                   "",
		"github:owner/repo#main":                              "",
		"github:owner/repo#v1.2.0":                            "",
		"git+https://host/x/y.git#semver:>=1.0":               "",
		"git+https://host/x/y.git#abcdef":                     "",
		"git+https://host/x/y.git#DEADBEE":                    "deadbee",
		"git+https://host/x/y.git#1234567":                    "1234567",
		"git+https://host/x/y.git#8c49a230beef":               "8c49a230beef",
		"git+file:///tmp/repo.git#" + strings.Repeat("a", 40): strings.Repeat("a", 40),
		// a SHA-256 repository's commit, abbreviated and whole (#9159)
		"git+file:///tmp/repo.git#" + strings.Repeat("a", 41): strings.Repeat("a", 41),
		"git+file:///tmp/repo.git#" + strings.Repeat("a", 64): strings.Repeat("a", 64),
		"git+file:///tmp/repo.git#" + strings.Repeat("a", 65): "",
	} {
		if got := GitPin(spec); got != want {
			t.Errorf("GitPin(%q) = %q, want %q", spec, got, want)
		}
	}
}

func TestSameRepoAndCloneOrigin(t *testing.T) {
	for _, c := range []struct {
		a, b string
		want bool
	}{
		{"git+https://git.example.com/a/b.git", "https://git.example.com/a/b.git", true},
		{"git+https://git.example.com/a/b", "https://git.example.com/a/b.git", true},
		{"https://GitHub.com/a/b.git", "https://github.com/a/b", true},
		{"git+https://git.example.com/a/b.git", "https://git.example.com/a/c.git", false},
		{"git+file:///tmp/x/repo.git", "file:///tmp/x/repo.git", true},
		{"", "https://git.example.com/a/b.git", false},
	} {
		if got := sameRepo(c.a, c.b); got != c.want {
			t.Errorf("sameRepo(%q, %q) = %v, want %v", c.a, c.b, got, c.want)
		}
	}
	dir := t.TempDir()
	cfg := "[core]\n\trepositoryformatversion = 0\n[remote \"origin\"]\n\turl = https://git.example.com/a/b.git\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n"
	if err := os.WriteFile(filepath.Join(dir, "config"), []byte(cfg), 0o644); err != nil {
		t.Fatal(err)
	}
	if got, want := cloneOrigin(dir), "https://git.example.com/a/b.git"; got != want {
		t.Errorf("cloneOrigin = %q, want %q", got, want)
	}
	if got := cloneOrigin(t.TempDir()); got != "" {
		t.Errorf("cloneOrigin of a folder with no config = %q", got)
	}
}

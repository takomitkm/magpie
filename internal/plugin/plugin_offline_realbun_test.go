package plugin

import (
	"bytes"
	"compress/gzip"
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

// The tests in plugin_gitupdate_test.go model Bun 1.5.0's offline refusal in
// the fake bun, which is only as good as the model. This one is Bun itself:
// a repository served the way GitHub serves one, magpie's fetch filling Bun's
// cache over the network, the network gone after that, and Bun's own
// `update --offline` installing the commit — which it will not do unless
// plugins/package.json and both halves of plugins/bun.lock name it, the thing
// the pin is for.
//
// It needs bun on PATH, so it skips on a machine without one; CI's test job
// installs Bun 1.5.0 (oven-sh/setup-bun) and runs it.

// servedGitHub is api.github.com for one repository, answered out of a bare
// repository on disk: the newest commit of a ref (what magpie asks of
// githubAPI) and the tarball of one (what Bun asks of $GITHUB_API_URL), with
// the archive's root folder named the way GitHub names it — owner-repo-<7>,
// which is the tag Bun records as the resolution and the .bun-tag, and the
// name it keys its install cache by.
//
// offline is the network being gone: with it set, a command run in plugins/ is
// pointed at a port nothing listens on, so an update that resolves the branch
// online fails as it does with the cable out, and one that installs from the
// cache proves it asked for nothing. tarballs counts the archives handed out,
// which is the ask an offline update may not make.
type servedGitHub struct {
	bare     string
	offline  atomic.Bool
	tarballs atomic.Int64
}

func (g *servedGitHub) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	// what Bun and magpie ask is worth seeing when a run goes wrong
	fmt.Fprintln(os.Stderr, "served github:", r.Method, r.URL.Path)
	p := strings.Split(strings.Trim(r.URL.Path, "/"), "/")
	if len(p) < 4 || p[0] != "repos" {
		http.NotFound(w, r)
		return
	}
	owner, repo, what := p[1], p[2], p[3]
	switch what {
	case "commits":
		sha, err := g.resolve(r.URL.Query().Get("sha"))
		if err != nil {
			http.Error(w, `{"message":"No commit found for SHA"}`, http.StatusUnprocessableEntity)
			return
		}
		fmt.Fprintf(w, `[{"sha": %q, "commit": {"message": "x"}}]`, sha)
	case "tarball":
		g.tarballs.Add(1)
		sha, err := g.resolve(strings.Join(p[4:], "/"))
		if err != nil {
			http.Error(w, `{"message":"Not Found"}`, http.StatusNotFound)
			return
		}
		// GitHub's archive of a commit: a gzipped tar whose one folder is named
		// for it (repository.rs's github_tarball_tag), which is what Bun reads
		// the commit, the .bun-tag and the cache entry off. Made whole before it
		// is written — a plugin's archive is a few kilobytes, and a pipe that
		// nobody drains holds a connection a test has no reason to wait on.
		tar, err := exec.Command("git", "-C", g.bare, "archive", "--format=tar",
			"--prefix="+owner+"-"+repo+"-"+sha[:min(7, len(sha))]+"/", sha).Output()
		if err != nil {
			http.Error(w, `{"message":"git archive failed"}`, http.StatusInternalServerError)
			return
		}
		var gzipped bytes.Buffer
		zw := gzip.NewWriter(&gzipped)
		if _, err := zw.Write(tar); err != nil {
			http.Error(w, `{"message":"gzip failed"}`, http.StatusInternalServerError)
			return
		}
		if err := zw.Close(); err != nil {
			http.Error(w, `{"message":"gzip failed"}`, http.StatusInternalServerError)
			return
		}
		w.Header().Set("Content-Type", "application/x-gzip")
		w.Header().Set("Content-Length", strconv.Itoa(gzipped.Len()))
		_, _ = w.Write(gzipped.Bytes())
	default:
		http.NotFound(w, r)
	}
}

// resolve is a ref's commit, as GitHub's API reads one: a branch, a tag, a
// full or abbreviated sha, or HEAD for the default branch's tip.
func (g *servedGitHub) resolve(ref string) (string, error) {
	if ref == "" {
		ref = "HEAD"
	}
	for _, want := range []string{ref + "^{commit}", "refs/heads/" + ref, "HEAD"} {
		out, err := exec.Command("git", "-C", g.bare, "rev-parse", "--verify", "--quiet", want).Output()
		if err == nil {
			return strings.TrimSpace(string(out)), nil
		}
	}
	return "", fmt.Errorf("no commit for %s", ref)
}

// realGitHubSandbox is a realBunSandbox whose GitHub is served from disk: the
// repository in it, the server answering for it, and the switch that takes the
// network away from the commands run in plugins/.
func realGitHubSandbox(t *testing.T, bare string) *servedGitHub {
	t.Helper()
	realBunSandbox(t)
	g := &servedGitHub{bare: bare}
	srv := httptest.NewServer(g)
	t.Cleanup(srv.Close)
	// magpie's own check of a repository's newest commit
	api := githubAPI
	githubAPI = srv.URL
	t.Cleanup(func() { githubAPI = api })
	// and Bun's: runTasks.rs reads GITHUB_API_URL for the tarball it downloads
	t.Setenv("GITHUB_API_URL", srv.URL)
	// where nothing listens: a connect that fails at once, as a cable out does
	// on a machine with no other route
	dead := "http://127.0.0.1:9"
	orig := bunCommand
	bunCommand = func(ctx context.Context, bun, dir string, args ...string) *exec.Cmd {
		cmd := orig(ctx, bun, dir, args...)
		// the fetch is made in a folder of its own and is the one thing the
		// network is for; a command in plugins/ gets no answer from GitHub
		fetching := strings.HasPrefix(filepath.Base(dir), fetchPrefix)
		if g.offline.Load() && !fetching {
			cmd.Env = putEnv(cmd.Env, "GITHUB_API_URL="+dead)
		}
		return cmd
	}
	t.Cleanup(func() { bunCommand = orig })
	return g
}

// putEnv is os/exec's rule for a repeated variable, made explicit: the last
// one set is the one the child reads.
func putEnv(env []string, kv string) []string {
	k := kv[:strings.Index(kv, "=")]
	var out []string
	for _, e := range env {
		if !strings.HasPrefix(e, k+"=") {
			out = append(out, e)
		}
	}
	return append(out, kv)
}

// lockSays is what plugins/bun.lock says of a dependency in each of the two
// places it is written: the workspaces section, whose literal an update
// resolves, and the packages entry, which is what was resolved.
func lockSays(t *testing.T, name string) (literal, resolved string) {
	t.Helper()
	b := mustRead(t, filepath.Join(Dir(), "bun.lock"))
	head, rest, ok := packagesAt(string(b))
	if !ok {
		t.Fatalf("plugins/bun.lock has no packages map:\n%s", b)
	}
	if m := regexp.MustCompile(`"` + regexp.QuoteMeta(name) + `": "([^"]*)"`).FindStringSubmatch(head); m != nil {
		literal = m[1]
	}
	if e := fetchedEntry(name, rest); e != "" {
		if m := regexp.MustCompile(`#([0-9a-f]{7,64})"`).FindStringSubmatch(e); m != nil {
			resolved = m[1]
		}
	}
	return literal, resolved
}

// pkgSays is what plugins/package.json says of a dependency.
func pkgSays(t *testing.T, name string) string {
	t.Helper()
	return depOf(t, string(mustRead(t, filepath.Join(Dir(), "package.json"))), name)
}

// offlineCycle is what magpie's update of one plugin is, with the network cut
// where magpie cuts it: the fetch has GitHub (it is what puts the commit in
// Bun's cache) and the run in plugins/ doesn't, so what it installs can only
// come from there. The archives it handed out while the run went is the ask
// that must not happen, and is counted rather than assumed. It is runBun
// rather than Update: the count is of the run alone, with the fetch's own asks
// before it.
func (g *servedGitHub) offlineCycle(t *testing.T, ctx context.Context, spec, name string) error {
	t.Helper()
	bun, err := Bun(ctx)
	if err != nil {
		return err
	}
	f, err := fetchFirst(ctx, bun, spec, nil, goneFrom(spec))
	if err != nil {
		return fmt.Errorf("fetch: %w", err)
	}
	asked := g.tarballs.Load()
	// runBun takes installMu itself, and mendPackageJSON with it: which is the
	// boundary a leftover pin is taken back at
	out, err := runBun(f.ctx, bun, "update", "--ignore-scripts", name)
	asked = g.tarballs.Load() - asked
	if err != nil {
		return fmt.Errorf("bun update: %w: %s", err, bunSaid(string(out), 6))
	}
	if asked != 0 {
		return fmt.Errorf("the update asked GitHub for %d tarball(s) with the network cut", asked)
	}
	return nil
}

// An offline git update, run against Bun 1.5.0 rather than against a model of
// it: the eight things the fake can't stand in for are checked in order — the
// commit the fetch had is installed with the network cut, both files say the
// branch again afterwards, both halves of the lock are as an install leaves
// them, and a second release moves the plugin as the first did, which is what
// proves the pin was temporary and not a freeze.
func TestGitUpdateOfflineWithRealBun(t *testing.T) {
	dir := t.TempDir()
	bare := filepath.Join(dir, "repo.git")
	repo := newGitRepo(t, bare)
	gh := realGitHubSandbox(t, bare)
	if !knowsOffline() {
		t.Skipf("bun %s has no --offline to test", BunInUse())
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	const spec, name = "github:owner/repo", "my-oc-plugin"

	// 1. the plugin is installed the way it is in the field: a branch spec
	// through GitHub, Bun resolving it to a commit
	t.Log("add github:owner/repo through the served repository")
	if _, err := Add(ctx, spec); err != nil {
		t.Fatalf("add: %v", err)
	}
	if v := Installed(spec); v != "1.0.0" {
		t.Fatalf("installed %s, want 1.0.0", v)
	}
	first := repoHead(t, repo)
	if c := GitCommit(spec); !SameCommit(c, first) {
		t.Fatalf("GitCommit = %s, want the repository's %s", c, first)
	}
	if l, _ := lockSays(t, name); l != spec {
		t.Fatalf("bun.lock's workspaces say %q after an install, want the spec", l)
	}

	// 2. the repository moves; 3. the network goes, with the fetch the one
	// thing left that has it; 4. magpie's update is Bun's own --offline
	repo.release("2.0.0")
	forgetHeads()
	second := repoHead(t, repo)
	if SameCommit(first, second) {
		t.Fatal("the release made no new commit")
	}
	gh.offline.Store(true)
	defer gh.offline.Store(false)
	t.Log("network cut for commands in plugins/; cycle to 2.0.0")
	if err := gh.offlineCycle(t, ctx, spec, name); err != nil {
		t.Fatalf("offline update: %v", err)
	}

	// 5. what is installed is the commit the fetch had
	if v := Installed(spec); v != "2.0.0" {
		t.Fatalf("the offline update left the plugin at %s, want 2.0.0", v)
	}
	if c := GitCommit(spec); !SameCommit(c, second) {
		t.Fatalf("installed commit %s, want the repository's %s", c, second)
	}
	// 6. package.json names the branch again, so the next update re-resolves it
	if got := pkgSays(t, name); got != spec {
		t.Fatalf("package.json keeps %q, want the branch spec %s", got, spec)
	}
	// 7. and so does the lock's workspaces, while its packages entry stays at
	// the commit that was installed — the state a git update leaves on its own
	literal, resolved := lockSays(t, name)
	if literal != spec {
		t.Fatalf("bun.lock's workspaces keep %q, want the branch spec %s", literal, spec)
	}
	if !SameCommit(resolved, second) {
		t.Fatalf("bun.lock's packages entry is at %q, want the commit installed %s", resolved, second)
	}
	if _, err := os.Stat(pinJournalPath()); !os.IsNotExist(err) {
		t.Fatalf("the transaction of a finished update is left on record: %v", err)
	}

	// 8. a second release moves it the same way: where the pin had frozen the
	// dependency, this is the update that would say it is done and change
	// nothing
	repo.release("3.0.0")
	forgetHeads()
	third := repoHead(t, repo)
	t.Log("cycle to 3.0.0")
	if err := gh.offlineCycle(t, ctx, spec, name); err != nil {
		t.Fatalf("second offline update: %v", err)
	}
	if v := Installed(spec); v != "3.0.0" {
		t.Fatalf("the plugin froze at %s after a second update, want 3.0.0", v)
	}
	if c := GitCommit(spec); !SameCommit(c, third) {
		t.Fatalf("installed commit %s, want %s", c, third)
	}
	if got := pkgSays(t, name); got != spec {
		t.Fatalf("package.json keeps %q after the second update, want the spec", got)
	}
	if literal, resolved := lockSays(t, name); literal != spec || !SameCommit(resolved, third) {
		t.Fatalf("bun.lock after the second update: %q at %q, want the spec at %s", literal, resolved, third[:7])
	}

	// and once more through the entry the hourly loop and the page use, where
	// an update that had to go online over the branch would fail outright with
	// the network cut
	repo.release("4.0.0")
	forgetHeads()
	t.Log("one cycle through magpie's own entry, Update")
	if err := Update(ctx); err != nil {
		t.Fatalf("update through magpie's own entry: %v", err)
	}
	if v := Installed(spec); v != "4.0.0" {
		t.Fatalf("installed %s after Update, want 4.0.0", v)
	}
	if got := pkgSays(t, name); got != spec {
		t.Fatalf("package.json keeps %q after Update, want the spec", got)
	}
}

// Without the pin, Bun's own --offline is the failure the field log has: the
// same sandbox, the same cut, and the change taken out. It is here as the red
// that the green above is measured against, and it says so in one line rather
// than leaving the next reader to wonder whether real Bun accepts a branch
// literal offline after all.
func TestRealBunOfflineRefusesABranchSpec(t *testing.T) {
	dir := t.TempDir()
	bare := filepath.Join(dir, "repo.git")
	repo := newGitRepo(t, bare)
	gh := realGitHubSandbox(t, bare)
	if !knowsOffline() {
		t.Skipf("bun %s has no --offline to test", BunInUse())
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	const spec, name = "github:owner/repo", "my-oc-plugin"
	if _, err := Add(ctx, spec); err != nil {
		t.Fatalf("add: %v", err)
	}
	repo.release("2.0.0")
	forgetHeads()
	second := repoHead(t, repo)

	// the fetch fills the cache; then the network goes
	bun, err := Bun(ctx)
	if err != nil {
		t.Fatal(err)
	}
	f, err := fetchFirst(ctx, bun, spec, nil, goneFrom(spec))
	if err != nil {
		t.Fatalf("fetch: %v", err)
	}
	if f.ctx == nil {
		t.Fatal("the fetch gave nothing to install from")
	}
	gh.offline.Store(true)
	defer gh.offline.Store(false)

	// Bun's --offline over the branch literal, with nothing pinned: the
	// command the fix is not there for
	installMu.Lock()
	out, err := bunCommand(f.ctx, bun, Dir(), "update", "--ignore-scripts", "--offline", name).CombinedOutput()
	installMu.Unlock()
	if err == nil {
		t.Fatal("bun update --offline installed a branch spec; the field log's failure is not Bun's")
	}
	said := ansi.ReplaceAllString(string(out), "")
	if !strings.Contains(said, "is not in the cache") {
		t.Fatalf("bun failed with something else than the cache miss: %s", bunSaid(said, 6))
	}
	// and the same command does install it with the commit pinned, which is
	// the whole of the fix, told by Bun rather than by the fake
	w := wantedOf(f.ctx)
	if w == nil || w.commit == "" || w.lockEntry == "" {
		t.Fatalf("the fetch gave no commit or lock entry to pin by: %+v", w)
	}
	if !SameCommit(w.commit, second) {
		t.Fatalf("the fetch had %s, want the repository's %s", w.commit, second)
	}
	installMu.Lock()
	finish, blocked := w.pinFetchedCommit([]string{"update", "--ignore-scripts", name})
	if finish == nil || blocked != nil {
		installMu.Unlock()
		t.Fatalf("nothing was pinned to install from the cache: %v", blocked)
	}
	out, err = bunCommand(f.ctx, bun, Dir(), "update", "--ignore-scripts", "--offline", name).CombinedOutput()
	undo := finish(true)
	installMu.Unlock()
	if err != nil {
		t.Fatalf("bun update --offline of the pinned spec: %v: %s", err, bunSaid(string(out), 6))
	}
	if undo != nil {
		t.Fatalf("the pin wasn't undone: %v", undo)
	}
	if v := Installed(spec); v != "2.0.0" {
		t.Fatalf("the pinned offline update installed %s, want 2.0.0", v)
	}
}

package plugin

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// bunLockReal is plugins/bun.lock in the shapes a real Bun 1.5.0 writes it,
// taken from a machine's own lock (the names and hashes are made up): the
// workspaces section repeating every dependency's spec and ending its list
// with a comma, a blank line between the packages entries and a comma after
// the last, an entry for a package actually named "packages", a scoped name,
// an entry with a bin, a branch ref with a slash in it, and an entry whose
// metadata holds an array. The pin cuts a lock by finding these rather than
// by being told they are there, so they are written down here and the pin is
// tested against them.
const bunLockReal = `{
  "lockfileVersion": 2,
  "configVersion": 1,
  "workspaces": {
    "": {
      "name": "magpie-plugins",
      "dependencies": {
        "@scope/one-auth": "github:first/one",
        "packages": "github:second/third",
        "two": "github:fourth/fifth#feat/branch-with-slash",
      },
    },
  },
  "packages": {
    "@scope/one-auth": ["@scope/one-auth@github:first/one#a1b2c3d", { "bin": { "one-auth": "./cli.mjs" } }, "first-one-a1b2c3d", "sha512-AAAA=="],

    "packages": ["packages@github:second/third#e4f5a6b", {}, "second-third-e4f5a6b", "sha512-BBBB=="],

    "two": ["two@github:fourth/fifth#c7d8e9f", { "os": ["linux", "win32"], "cpu": ["x64"] }, "fourth-fifth-c7d8e9f", "sha512-CCCC=="],
  }
}
`

// pluginsPJ is plugins/package.json for the same three plugins, as magpie
// writes it.
const pluginsPJ = `{
  "name": "magpie-plugins",
  "private": true,
  "dependencies": {
    "@scope/one-auth": "github:first/one",
    "packages": "github:second/third",
    "two": "github:fourth/fifth#feat/branch-with-slash"
  }
}
`

// the branch "two" is installed from, the commit the fetch had, and the entry
// that fetch's own bun.lock wrote for it — the fetch's entry has an array in
// its metadata too, so a cut that stopped at an inner bracket would be caught
// on the way in as well as on the way out.
const (
	twoBranch = "github:fourth/fifth#feat/branch-with-slash"
	twoCommit = "9f8e7d6"
	twoEntry  = `"two": ["two@github:fourth/fifth#9f8e7d6", { "os": ["darwin"], "bin": { "two": "./cli.mjs" } }, "fourth-fifth-9f8e7d6", "sha512-DDDD=="]`
	// what plugins/bun.lock says of "two" before this update
	twoOldEntry = `"two": ["two@github:fourth/fifth#c7d8e9f", { "os": ["linux", "win32"], "cpu": ["x64"] }, "fourth-fifth-c7d8e9f", "sha512-CCCC=="]`
)

// pluginsHome is a HOME of the test's own, set once: plugins/ is made in it by
// pluginsFiles, which a test runs again to have the two files as a fresh
// install leaves them.
func pluginsHome(t *testing.T) {
	t.Helper()
	dir := t.TempDir()
	t.Setenv("HOME", dir)
	t.Setenv("USERPROFILE", dir)
	t.Setenv("XDG_CONFIG_HOME", filepath.Join(dir, "config"))
}

// pluginsFiles is the plugins/ of an install that has the three plugins of the
// fixture, with no journal of an earlier run, and returns a wanted as a git
// fetch of "two" leaves it.
func pluginsFiles(t *testing.T) *wanted {
	t.Helper()
	if err := os.MkdirAll(Dir(), 0o755); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"package.json", "bun.lock"} {
		// one test leaves a file of these un-writable on purpose
		if st, err := os.Stat(filepath.Join(Dir(), name)); err == nil && st.IsDir() {
			if err := os.RemoveAll(filepath.Join(Dir(), name)); err != nil {
				t.Fatal(err)
			}
		}
	}
	for name, body := range map[string]string{"package.json": pluginsPJ, "bun.lock": bunLockReal} {
		if err := os.WriteFile(filepath.Join(Dir(), name), []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.Remove(pinJournalPath()); err != nil && !errors.Is(err, os.ErrNotExist) {
		t.Fatal(err)
	}
	return &wanted{name: "two", commit: twoCommit, lockEntry: twoEntry}
}

// pinIt pins the way an offline update of w would, and fails the test when the
// pin is refused or isn't made at all: these tests are about what a run leaves
// behind, so it has to be the run's own function that leaves it.
func pinIt(t *testing.T, w *wanted) func(bool) error {
	t.Helper()
	finish, blocked := w.pinFetchedCommit([]string{"update", "--ignore-scripts", w.name})
	if blocked != nil {
		t.Fatalf("the pin was refused: %v", blocked)
	}
	if finish == nil {
		t.Fatal("nothing was pinned")
	}
	return finish
}

// readPlugins is what the two files and the journal say now.
func readPlugins(t *testing.T) (pj, lock, journal string) {
	t.Helper()
	b, _ := os.ReadFile(filepath.Join(Dir(), "package.json"))
	l, _ := os.ReadFile(filepath.Join(Dir(), "bun.lock"))
	j, _ := os.ReadFile(pinJournalPath())
	return string(b), string(l), string(j)
}

// depOf is what plugins/package.json says a dependency is, "" when it lists
// no such thing.
func depOf(t *testing.T, pj, name string) string {
	t.Helper()
	var m struct {
		Dependencies map[string]string `json:"dependencies"`
	}
	if json.Unmarshal([]byte(pj), &m) != nil {
		t.Fatalf("package.json isn't read as JSON any more: %s", pj)
	}
	return m.Dependencies[name]
}

// The pin of an offline git update is made on the two files as Bun writes
// them, not as they were hoped to look: the entry it takes for a run is the
// whole one (metadata arrays and all), the file with a dependency named
// "packages" is cut at the map rather than at that name, and an undo puts the
// branch back in both places while keeping what the run resolved — so that a
// lock left at the fetched commit still says so, which is what an install
// leaves behind.
func TestOfflinePinOnARealLockfile(t *testing.T) {
	pluginsHome(t)
	w := pluginsFiles(t)

	// the shapes the cut assumes, checked on the fixture itself
	_, rest, ok := packagesAt(bunLockReal)
	if !ok {
		t.Fatal("packagesAt found no packages map in a lock Bun wrote")
	}
	if !strings.HasPrefix(rest, `  "packages": {`) {
		t.Fatalf("packagesAt cut at %q, not at the map", first(rest, 60))
	}
	if got := fetchedEntry("two", rest); got != twoOldEntry {
		// twoOldEntry runs past two arrays in its metadata: a cut at the first
		// bracket met ends at "win32"] and leaves the rest of the line to be
		// replaced by nothing
		t.Fatalf("fetchedEntry cut %q, want the entry to its closing bracket", got)
	}

	finish := pinIt(t, w)

	// while the run is in flight, both files name the commit
	pj, lock, journal := readPlugins(t)
	if got := depOf(t, pj, "two"); got != "github:fourth/fifth#"+twoCommit {
		t.Fatalf("package.json is pinned to %q", got)
	}
	if !strings.Contains(lock, `"two": "github:fourth/fifth#`+twoCommit+`"`) {
		t.Fatalf("bun.lock's workspaces aren't pinned:\n%s", lock)
	}
	if !strings.Contains(lock, twoEntry) || strings.Contains(lock, "#c7d8e9f") {
		t.Fatalf("bun.lock's packages entry isn't the fetch's:\n%s", lock)
	}
	// the untouched neighbours: the "packages" dependency, the scoped one, the
	// blank lines and the commas bun writes
	if !strings.Contains(lock, `"packages": ["packages@github:second/third#e4f5a6b"`) ||
		!strings.Contains(lock, `"first-one-a1b2c3d"`) ||
		strings.Count(lock, "\n\n") != strings.Count(bunLockReal, "\n\n") {
		t.Fatalf("the pin took something of the other entries with it:\n%s", lock)
	}
	// and the transaction is on record, which is what a killed magpie needs
	var j struct {
		Name, Pinned, Literal string
	}
	if json.Unmarshal([]byte(journal), &j) != nil || j.Name != "two" ||
		j.Pinned != "github:fourth/fifth#"+twoCommit || j.Literal != twoBranch {
		t.Fatalf("the journal says %q, want two / %s / %s", journal, "github:fourth/fifth#"+twoCommit, twoBranch)
	}

	// the run installed what was fetched: the branch comes back, the resolved
	// commit stays
	if err := finish(true); err != nil {
		t.Fatalf("undo: %v", err)
	}
	pj, lock, journal = readPlugins(t)
	if got := depOf(t, pj, "two"); got != twoBranch {
		t.Fatalf("package.json keeps %q, want the branch %s", got, twoBranch)
	}
	if !strings.Contains(lock, `"two": "`+twoBranch+`"`) {
		t.Fatalf("bun.lock's workspaces kept the commit:\n%s", lock)
	}
	if !strings.Contains(lock, twoEntry) {
		t.Fatalf("bun.lock's packages entry was frozen back to the branch:\n%s", lock)
	}
	if journal != "" {
		t.Fatalf("the journal of a finished transaction is left: %s", journal)
	}
}

// A magpie killed between the pin and the undo leaves the files naming a
// commit, which is the state that freezes a plugin: an update of a spec that
// names a commit never asks the branch anything. The journal is what the next
// one — or magpie's own start — undoes it by, without the run that made it.
func TestUnpinLeftoverUndoesAKilledRunsPin(t *testing.T) {
	pluginsHome(t)
	w := pluginsFiles(t)
	finish := pinIt(t, w)
	_ = finish // never called: this is the magpie that was stopped mid-run

	pj, lock, journal := readPlugins(t)
	if depOf(t, pj, "two") != "github:fourth/fifth#"+twoCommit || journal == "" {
		t.Fatalf("the leftover isn't the one to recover from: %s / %s", pj, journal)
	}

	unpinLeftover()

	pj, lock, journal = readPlugins(t)
	if got := depOf(t, pj, "two"); got != twoBranch {
		t.Fatalf("package.json still says %q, want the branch back", got)
	}
	if !strings.Contains(lock, `"two": "`+twoBranch+`"`) {
		t.Fatalf("bun.lock's workspaces still say the commit:\n%s", lock)
	}
	// the resolved commit is kept: the run may well have installed it before
	// magpie was stopped, and a lock naming it is what an install leaves
	if !strings.Contains(lock, "#"+twoCommit) {
		t.Fatalf("the leftover undo lost what the run resolved:\n%s", lock)
	}
	if journal != "" {
		t.Fatalf("the journal stands after a finished undo: %s", journal)
	}
}

// A journal whose files no longer name the pin has no transaction left in it:
// bun wrote over them, or someone changed the spec by hand. Asking again for
// such a journal would pin nothing and stop every later update from pinning.
func TestUnpinLeftoverWithNothingLeftToUndo(t *testing.T) {
	pluginsHome(t)
	w := pluginsFiles(t)
	_ = pinIt(t, w)
	// as after a run that rewrote the files itself
	pj, lock, _ := readPlugins(t)
	if err := os.WriteFile(filepath.Join(Dir(), "package.json"),
		[]byte(strings.Replace(pj, "github:fourth/fifth#"+twoCommit, "github:fourth/fifth#1234abc", 1)), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(Dir(), "bun.lock"),
		[]byte(strings.Replace(lock, "github:fourth/fifth#"+twoCommit, "github:fourth/fifth#1234abc", 1)), 0o644); err != nil {
		t.Fatal(err)
	}
	unpinLeftover()
	if _, _, journal := readPlugins(t); journal != "" {
		t.Fatalf("a journal with nothing in the files to undo stands still: %s", journal)
	}
	// and with the journal gone the next update pins again
	pluginsFiles(t)
	if finish, blocked := w.pinFetchedCommit([]string{"update", "--ignore-scripts", "two"}); finish == nil || blocked != nil {
		t.Fatalf("no pin after the leftover was cleared: %v", blocked)
	}
}

// An undo that can't be made is not swallowed: the journal stays so the next
// bun run and magpie's start ask again, the error reaches the caller of the
// run, and no further pin is made over an unfinished one — until a day of
// asking has gone by, which is a plugins/ magpie can't mend, and is given up
// on once rather than repeated at every command.
func TestUnpinLeftoverKeepsTrying(t *testing.T) {
	pluginsHome(t)
	w := pluginsFiles(t)
	finish := pinIt(t, w)
	// plugins/ can't be written: package.json reads as well as ever, so the
	// undo gets as far as putting the branch down and fails there — which is
	// the failure a shadowed error variable used to lose entirely
	if os.Geteuid() == 0 {
		t.Skip("run as root, where a folder's mode doesn't make it unwritable")
	}
	if err := os.Chmod(Dir(), 0o500); err != nil {
		t.Fatal(err)
	}
	failed := finish(true) != nil
	if err := os.Chmod(Dir(), 0o700); err != nil {
		t.Fatal(err)
	}
	if !failed {
		t.Fatal("an undo that couldn't write plugins/ said nothing")
	}
	pj, lock, journal := readPlugins(t)
	if journal == "" {
		t.Fatal("a failed undo called off its journal")
	}
	if depOf(t, pj, "two") != "github:fourth/fifth#"+twoCommit ||
		!strings.Contains(lock, "github:fourth/fifth#"+twoCommit) {
		t.Fatalf("the failed undo left the files in another state:\n%s\n%s", pj, lock)
	}

	// an undo that can't be made is asked for again rather than pinned over:
	// package.json can't be read as a list of dependencies now, so nothing
	// further is pinned while that stands
	if err := os.WriteFile(filepath.Join(Dir(), "package.json"), []byte("{ not json\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, blocked := w.pinFetchedCommit([]string{"update", "--ignore-scripts", "two"}); blocked == nil {
		t.Fatal("a second pin was made over an unfinished one")
	}

	// a day of failing boundaries doesn't buy its removal: the journal is the only
	// note of the spec the pin replaced, and without it the plugin stays frozen
	// the moment plugins/ can be written again, with nothing left to undo by
	old := time.Now().Add(-24*time.Hour - time.Hour)
	if err := os.Chtimes(pinJournalPath(), old, old); err != nil {
		t.Fatal(err)
	}
	if err := unpinLeftover(); err == nil {
		t.Fatal("unpinLeftover was satisfied with an unreadable package.json")
	}
	if _, _, journal := readPlugins(t); journal == "" {
		t.Fatal("failing for a day threw the record away")
	}
	// and that same record is what undoes the pin once there's a way to write it
	if err := os.WriteFile(filepath.Join(Dir(), "package.json"), []byte(pluginsPJ), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := unpinLeftover(); err != nil {
		t.Fatalf("the kept journal didn't undo the pin once it could: %v", err)
	}
	pj, lock, journal = readPlugins(t)
	if journal != "" {
		t.Fatal("the journal stands after the undo it was kept for")
	}
	if got := depOf(t, pj, "two"); got != twoBranch || !strings.Contains(lock, `"two": "`+twoBranch+`"`) {
		t.Fatalf("the late undo left %q / %s", got, lock)
	}
}

// A journal magpie can't read is put aside under its own name rather than
// deleted: if the files around it name a commit, it is the only note of the spec
// the pin replaced. Removing it quietly is the freeze with the record destroyed,
// so the bytes stay where a person can find them and the name is free again for a
// pin that can undo itself.
func TestCorruptJournalIsPutAsideNotDeleted(t *testing.T) {
	pluginsHome(t)
	w := pluginsFiles(t)
	path := pinJournalPath()
	if err := os.WriteFile(path, []byte("{ the fields magpie undoes by are gone"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, left := readPinJournal(); left {
		t.Fatal("an unreadable journal read as a transaction to undo")
	}
	if _, err := os.Stat(path); !os.IsNotExist(err) {
		t.Fatal("the unreadable journal is still where the next pin would be written over it")
	}
	b, err := os.ReadFile(path + ".broken")
	if err != nil || !strings.Contains(string(b), "fields magpie undoes by") {
		t.Fatalf("the unreadable journal wasn't kept for whoever can read it: %v (%s)", err, b)
	}
	if finish, blocked := w.pinFetchedCommit([]string{"update", "--ignore-scripts", "two"}); finish == nil || blocked != nil {
		t.Fatalf("nothing was pinned once the unreadable journal was put aside: %v", blocked)
	}
}

// Magpie's own start takes back the pin of the magpie that ended: KeepUpdated
// runs at the start, where the fetch folders and the clones a crash left are
// swept as well, so a plugin whose update was interrupted is read as following
// its branch again from that first round — and not only once a bun command
// happens to come along.
func TestMagpieStartUndoesALeftoverPin(t *testing.T) {
	pluginsHome(t)
	w := pluginsFiles(t)
	pinIt(t, w)
	if _, _, journal := readPlugins(t); journal == "" {
		t.Fatal("nothing to recover by")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel() // the start's own round, ending where the loop would wait
	KeepUpdated(ctx)
	pj, lock, journal := readPlugins(t)
	if got := depOf(t, pj, "two"); got != twoBranch {
		t.Fatalf("magpie started with the plugin pinned to %q", got)
	}
	if !strings.Contains(lock, `"two": "`+twoBranch+`"`) {
		t.Fatalf("magpie started with bun.lock naming the commit:\n%s", lock)
	}
	if journal != "" {
		t.Fatalf("the journal of the run that ended stands still: %s", journal)
	}
}

// setDep has to say when the file it means to change can't be changed: it read
// the literal and means to write one back, so a lost error there is a pin the
// caller believes it took off. It is tested on its own because an undo's other
// file fails in the same situation and would hide it.
func TestSetDepSaysWhenItCantWrite(t *testing.T) {
	pluginsHome(t)
	pluginsFiles(t)
	if os.Geteuid() == 0 {
		t.Skip("run as root, where a folder's mode doesn't make it unwritable")
	}
	path := filepath.Join(Dir(), "package.json")
	had := string(mustRead(t, path))
	if err := os.Chmod(Dir(), 0o500); err != nil {
		t.Fatal(err)
	}
	changed, err := setDep(path, "two", twoBranch, "github:fourth/fifth#"+twoCommit)
	if cerr := os.Chmod(Dir(), 0o700); cerr != nil {
		t.Fatal(cerr)
	}
	if err == nil {
		t.Fatal("setDep wrote into a folder that takes no writes")
	}
	if changed {
		t.Fatal("setDep says it changed a file it couldn't write")
	}
	if string(mustRead(t, path)) != had {
		t.Fatal("setDep's failure left a half-written package.json")
	}
	// and the same call does write when it can
	if changed, err := setDep(path, "two", twoBranch, "github:fourth/fifth#"+twoCommit); err != nil || !changed {
		t.Fatalf("setDep changed=%v err=%v, want the write made", changed, err)
	}
	if got := depOf(t, string(mustRead(t, path)), "two"); got != "github:fourth/fifth#"+twoCommit {
		t.Fatalf("package.json says %q after the write", got)
	}
	// a file that says something else isn't this transaction to change
	if changed, err := setDep(path, "two", twoBranch, "github:fourth/fifth#0000000"); err != nil || changed {
		t.Fatalf("setDep over a literal that is not the one named: changed=%v err=%v", changed, err)
	}
	if got := depOf(t, string(mustRead(t, path)), "two"); got != "github:fourth/fifth#"+twoCommit {
		t.Fatalf("package.json was changed to %q by a write that should not have been made", got)
	}
}

// first is a test's shortening of a string.
func first(s string, n int) string {
	if len(s) > n {
		return s[:n]
	}
	return s
}

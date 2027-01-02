package plugin

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/yetone/magpie/internal/appdir"
	"github.com/yetone/magpie/internal/edit"
	"github.com/yetone/magpie/internal/lazyre"
	"github.com/yetone/magpie/internal/proc"
	"github.com/yetone/magpie/internal/update"
)

// An install asks its registry before it takes installMu. Bun fetches and
// installs in one command, and a registry that took the ask and never
// answered held that command, and every other plugin's install, update
// and removal behind it, for the 5 minutes the page gives one (#11353). So
// the package is added in a folder of its own first (fetchFirst), which
// brings all of it into Bun's install cache, and with installMu held Bun
// only puts it in plugins/ from there, with --offline. A registry that
// says nothing holds up its own plugin alone.

// fetched is what an install had of its package before installMu.
type fetched struct {
	// ctx is the install's, for the add in plugins/: with npm's own
	// registry when that is where the package was had (npmOwn), and with
	// what was had of it (wanted)
	ctx context.Context
	// npm is why npm didn't give a community package, dist its tarball
	// from the community repo's dist branch, had in its place (fetchDist),
	// and distErr why that branch didn't give it either
	npm     error
	dist    *distTarball
	distErr error
}

// wanted is what a bun run in plugins/ is to install from the cache.
type wanted struct {
	name string
	// pkg is the package fetched, also when its version can't be told and
	// name is ""
	pkg string
	// version is the one fetched, or commit for a git plugin; both ""
	// when whatever the cache has will do
	version, commit string
	// lockEntry is the line bun.lock wrote for a fetched git plugin:
	// "<name>": ["<name>@<repo>#<commit>", <meta>, "<tag>", "<integrity>"]
	// Bun's offline install needs plugins/bun.lock to name the commit the
	// fetch put in the cache; a branch spec in package.json is resolved
	// from the network, even with --offline.
	lockEntry string
	// only is why nothing was fetched: the cache is all there is then,
	// and Bun isn't run online with installMu held to hear it again
	only error
}

type wantedKey struct{}

func (f *fetched) want(w wanted) *fetched {
	f.ctx = context.WithValue(f.ctx, wantedKey{}, &w)
	return f
}

func wantedOf(ctx context.Context) *wanted {
	w, _ := ctx.Value(wantedKey{}).(*wanted)
	return w
}

// fromCache runs the bun command args names in plugins/ from Bun's cache
// alone, when ctx says what is to come from there. ok is whether it did
// what it was run for: Bun exited 0, and the version there now is the one
// fetched, not an older one the cache or bun.lock has. When it isn't, err
// is why there is nothing to run online for (wanted.only), or nil: a Bun
// that can't finish offline (another plugin's files gone from the cache, a
// cache turned off, a bun.lock that has a dependency at another version)
// is run as it was before there was a cache to go by. Two other answers come
// from here too: an undo that couldn't be made after the plugin was installed
// (the directory names a commit instead of the branch, which is said rather than
// lost, because a plugin that stops following its branch is the one thing the pin
// may not do), and a pin of an earlier run that no undo has taken back — which
// stops the command outright, offline and online alike, and is not returned as a
// cache miss. installMu held.
func fromCache(ctx context.Context, bun string, args ...string) (ok bool, err error) {
	w := wantedOf(ctx)
	if w == nil {
		return false, nil
	}
	finish, blocked := w.pinFetchedCommit(args)
	if blocked != nil {
		// neither the offline run nor the online retry of it: both read the same
		// pinned files, and both would report the plugin moved while staying on
		// the commit a finished run left behind. Not a cache miss either — that
		// word tells runBun to ask again online.
		return false, blocked
	}
	out, rerr := bunCommand(ctx, bun, Dir(), slices.Insert(slices.Clone(args), 2, "--offline")...).CombinedOutput()
	if rerr == nil && w.in() {
		if finish != nil {
			if uerr := finish(true); uerr != nil {
				return true, fmt.Errorf("installed %s from Bun's cache, but %w", w.name, uerr)
			}
		}
		return true, nil
	}
	if finish != nil {
		// the run is to be made online, where a spec at a commit is what keeps it
		// from the branch it follows: the undo is asked for again through the
		// journal before that happens, and when even that fails the online run is
		// stopped with it, not allowed past it
		if uerr := finish(false); uerr != nil {
			log.Printf("plugins: %s: not put back by hand, so from its journal: %v", w.name, uerr)
			if uerr = unpinLeftover(); uerr != nil {
				return false, fmt.Errorf("%s wasn't put back to the branch it follows, so it wasn't asked for online either: %w", w.name, uerr)
			}
		}
	}
	if w.only != nil {
		return false, w.only
	}
	log.Printf("plugins: %s: not put in from Bun's cache, so asked for again: %v: %s", w.name, rerr, bunSaid(string(out), 3))
	return false, nil
}

// pinJournalName is the file plugins/ keeps while an offline git update has its
// dependency pinned to a commit. It goes away only once the files are known to
// name the branch again — not because undoing it has been failing for a while,
// which is the very state it is kept for. What an unfinished pin costs is one
// line in the log per run of magpie (pinSaid), not its record.
const pinJournalName = ".offline-pin.json"

// pinSaid is the plugins magpie has said an unfinished pin about already:
// unpinLeftover is met at every bun command, and the same line at each of them
// teaches nobody anything new.
var pinSaid sync.Map

// pinJournal is the record of one unfinished pin: what was written, in place
// of what, so that a magpie killed mid-run — by its own defer not being run,
// by a Stop, by a power cut — has its transaction undone by the next one.
//
// It matters because a pin that stays is not a wart but the bug this whole
// change is here to avoid: plugins/package.json naming a commit reads back as
// a spec the user pinned on purpose, and an update never re-resolves one, so
// the plugin would freeze at that commit for good.
type pinJournal struct {
	// Name is the plugin whose dependency was pinned
	Name string `json:"name"`
	// Pinned is what was put in its place: "<repo>#<commit>"
	Pinned string `json:"pinned"`
	// Literal is what the files said before, and must say again
	Literal string `json:"literal"`
	// Made is when, for the log line of an undo that comes after a restart
	Made string `json:"made"`
}

func pinJournalPath() string { return filepath.Join(Dir(), pinJournalName) }

// readPinJournal is the transaction plugins/ is in the middle of, if any.
func readPinJournal() (pinJournal, bool) {
	b, err := os.ReadFile(pinJournalPath())
	if err != nil {
		return pinJournal{}, false
	}
	var j pinJournal
	if json.Unmarshal(b, &j) != nil || j.Name == "" || j.Pinned == "" || j.Literal == "" {
		// One journal magpie can't undo itself by. It isn't thrown away: if the
		// files around it name a commit, this is the only note of what the
		// commit replaced, and a human may still read it — so it is put aside
		// under its own name, as cutPackageJSON keeps a package.json it cut
		// (.broken), and the write is said out loud rather than done quietly.
		broken := pinJournalPath() + ".broken"
		log.Printf("plugins: an unfinished pin can't be read from %s: %s — kept as %s for whoever can",
			pinJournalName, firstLine(string(b)), broken)
		if err := os.Rename(pinJournalPath(), broken); err != nil {
			log.Printf("plugins: and it couldn't even be moved aside: %v", err)
		}
		return pinJournal{}, false
	}
	return j, true
}

// firstLine is the start of a file, said short enough for a log line.
func firstLine(s string) string {
	if i := strings.IndexByte(s, '\n'); i >= 0 {
		s = s[:i]
	}
	s = strings.TrimSpace(s)
	if len(s) > 80 {
		return s[:80] + "…"
	}
	return s
}

// write says the pin has begun, before the pin is made: without the journal
// there is nothing to undo a pin by after a magpie that died mid-run.
func (j pinJournal) write() error {
	b, err := json.MarshalIndent(j, "", "  ")
	if err != nil {
		return err
	}
	return edit.WriteAtomic(pinJournalPath(), append(b, '\n'))
}

// done is called when the journal's files say what they said before the pin,
// or no longer say the pin at all: either way there is no transaction left.
func (j pinJournal) done() {
	if err := os.Remove(pinJournalPath()); err != nil && !errors.Is(err, os.ErrNotExist) {
		log.Printf("plugins: %s: the pin of its offline update couldn't be called off: %v", j.Name, err)
	}
}

// undo puts the branch literal back where the pin put a commit: in
// plugins/package.json's dependency and in the part of plugins/bun.lock that
// repeats it. The lock's packages entry stays at the commit the run installed,
// which is the state a git update leaves on its own.
//
// It reads the files as they are now rather than writing back what they were,
// so that a bun run that rewrote them in the meantime keeps its own changes.
// An error is only for a file that couldn't be made to say the branch again;
// a file that no longer names the pinned spec has nothing of this transaction
// in it, and is left alone. installMu held.
func (j pinJournal) undo() error {
	var errs []error
	if _, err := setDep(filepath.Join(Dir(), "package.json"), j.Name, j.Pinned, j.Literal); err != nil && !errors.Is(err, os.ErrNotExist) {
		errs = append(errs, fmt.Errorf("package.json couldn't be put back: %w", err))
	}
	lockPath := filepath.Join(Dir(), "bun.lock")
	if cur, err := os.ReadFile(lockPath); err != nil {
		if !errors.Is(err, os.ErrNotExist) {
			errs = append(errs, fmt.Errorf("bun.lock couldn't be read: %w", err))
		}
	} else {
		head, rest, ok := packagesAt(string(cur))
		if !ok {
			errs = append(errs, fmt.Errorf("bun.lock has no packages section to keep"))
		} else if !strings.Contains(head, `"`+j.Name+`": "`+j.Pinned+`"`) {
			// as with package.json: no pin of this transaction to take out
		} else if err := edit.WriteAtomic(lockPath, []byte(strings.Replace(head,
			`"`+j.Name+`": "`+j.Pinned+`"`, `"`+j.Name+`": "`+j.Literal+`"`, 1)+rest)); err != nil {
			errs = append(errs, fmt.Errorf("bun.lock couldn't be put back: %w", err))
		}
	}
	return errors.Join(errs...)
}

// unpinLeftover finishes the transaction a magpie that was killed, crashed, or
// lost power mid-update left unfinished: it puts back the branch the pinned
// leftover was written over, and calls off the journal only when the files are
// known to say the branch again.
//
// Its error says plugins/ is still mid-transaction, which is not a thing to run
// Bun over: an update of a spec naming a commit asks that branch nothing, so
// either command — the offline one and the online retry of it — would install
// the leftover commit and report the plugin updated. fromCache stops on it
// rather than counting it as a cache miss.
//
// The journal is kept until the undo is actually made, however long that takes.
// What it holds is the only record of the spec the pin replaced; dropping it
// after a day of failing is the permanent freeze this change exists to avoid,
// arrived at by a different road — a permissions fix, a file handle Windows
// finally lets go of, and there would be nothing left to undo by. What is
// limited instead is the saying: once per plugin per run of magpie.
//
// It is run where plugins/ is about to be read or written — at magpie's start
// (KeepUpdated) and at each bun command's mending (mendPackageJSON) — because the
// leftover's harm is read into the plan before it is acted on. installMu held.
func unpinLeftover() error {
	j, ok := readPinJournal()
	if !ok {
		return nil
	}
	err := j.undo()
	if err == nil {
		log.Printf("plugins: %s: the branch its updates come from was put back after a run that didn't finish%s",
			j.Name, pinnedSince(j.Made))
		pinSaid.Delete(j.Name)
		j.done()
		return nil
	}
	if _, first := pinSaid.LoadOrStore(j.Name, true); first {
		log.Printf("plugins: %s: still pinned at %s, so its update is stopped rather than made over it: %v",
			j.Name, j.Pinned, err)
	}
	return fmt.Errorf("%s is left at %s by an update that never finished its undo, and it can't be put back: %w",
		j.Name, j.Pinned, err)
}

// pinnedSince is the " (pinned since 2027-01-01T10:00:00Z)" of an undo after a
// restart, which is worth knowing: it says how long the plugin was frozen.
func pinnedSince(made string) string {
	if made == "" {
		return ""
	}
	return " (pinned since " + made + ")"
}

// pinFetchedCommit, for a bun update --offline of a git plugin, tells three
// things apart — which is the whole of the care here, because two of them look
// the same from where the command is run:
//
//	finish nil,  blocked nil  — nothing to pin. Run the command as it is.
//	finish set,  blocked nil  — the files name the fetched commit now. Call
//	                            finish after the run, whatever it says.
//	finish nil,  blocked set  — an update before this one left the plugin
//	                            pinned and that pin can't be undone. Run
//	                            nothing: not the offline command, and not the
//	                            online retry of it.
//
// Running anything over an undone pin is the harm, not a delay: the files name a
// commit, a commit is a spec no update re-resolves, so both commands install
// what is already there and report the plugin updated. What the plugin is then
// held at is a commit from a run that ended, which is what this whole change
// exists to avoid — reached by the road of failing to put it back rather than by
// the road of being killed over it.
//
// A pin of another plugin doesn't stop this one: the leftover is one dependency's
// literal in files every plugin's update writes, and pinning, running and undoing
// touch only the named one. Its own journal is asked about again at every
// boundary, which is where its undo comes from in the end.
//
// Why the pin at all: Bun 1.5.0's --offline update of a git dependency
// re-resolves the branch from the network even with the commit already in its
// cache and in bun.lock, and fails with "is not in the cache" — so every git
// update fetched the commit twice, once into the cache by the fetch and once
// online by the command that couldn't use it (92 of the 99 cache misses in the
// field log). An --offline update of a spec pinned to a commit installs from the
// cache, and --offline add of a plugin whose fetch already filled the cache does
// too, which is why only the update fell back. Pinning the two files for the run
// is what lets the fetch's cache be used; putting the branch literal back after
// it is what keeps the next update re-resolving the branch. installMu held.
func (w *wanted) pinFetchedCommit(args []string) (finish func(bool) error, blocked error) {
	if len(args) < 1 || args[0] != "update" {
		return nil, nil
	}
	// the boundary that got here (mendPackageJSON, before every command that
	// reads these files) already asked for the undo of a leftover, so a journal
	// still standing is one that couldn't be finished, not one not yet tried
	if j, left := readPinJournal(); left && j.Name == w.name {
		return nil, fmt.Errorf("%s is still pinned at %s by an update that never finished its undo: it is not updated until that is undone",
			j.Name, j.Pinned)
	}
	return w.pinForTheRun(args), nil
}

// pinForTheRun is the pin itself: plugins/package.json and plugins/bun.lock
// written to name the commit fetchAlone put in Bun's cache, with the function
// that ends the transaction returned with it. nil is returned when there is
// nothing to pin: a non-git fetch, a spec already at a commit, a lock with no
// entry read from the fetch, or a file that won't be written. installMu held.
func (w *wanted) pinForTheRun(args []string) func(bool) error {
	if w.commit == "" || w.lockEntry == "" || w.name == "" {
		return nil
	}
	// The resolution in the entry is "<name>@<repo>#<commit>".
	var repo string
	switch {
	case strings.Contains(w.lockEntry, "@github:"):
		repo = "github:" + strings.SplitN(w.lockEntry, "@github:", 2)[1]
	case strings.Contains(w.lockEntry, "@git+"):
		repo = "git+" + strings.SplitN(w.lockEntry, "@git+", 2)[1]
	case strings.Contains(w.lockEntry, "@https://github.com/"):
		repo = "https://github.com/" + strings.SplitN(w.lockEntry, "@https://github.com/", 2)[1]
	}
	if repo == "" {
		return nil
	}
	if c := strings.Index(repo, "#"); c >= 0 {
		repo = repo[:c]
	}
	if r := strings.Index(repo, `"`); r >= 0 {
		repo = repo[:r]
	}
	pinned := repo + "#" + w.commit
	pjPath := filepath.Join(Dir(), "package.json")
	lockPath := filepath.Join(Dir(), "bun.lock")
	oldPJ, errPJ := os.ReadFile(pjPath)
	oldLock, errLock := os.ReadFile(lockPath)
	if errPJ != nil || errLock != nil {
		return nil
	}
	var pj map[string]json.RawMessage
	if json.Unmarshal(oldPJ, &pj) != nil {
		return nil
	}
	var deps map[string]string
	if raw := pj["dependencies"]; raw != nil {
		if json.Unmarshal(raw, &deps) != nil {
			return nil
		}
	}
	// The literal the files keep afterwards: the spec plugins/ holds now.
	literal := deps[w.name]
	if literal == "" || !IsGit(literal) || GitPin(literal) != "" {
		// not a dependency (an update names one), an npm spec, or already
		// fixed at a commit: nothing to retie
		return nil
	}
	j := pinJournal{Name: w.name, Pinned: pinned, Literal: literal,
		Made: time.Now().UTC().Format(time.RFC3339)}
	// The journal is written before the pin: with nothing to undo by, a
	// magpie killed mid-run leaves a plugin frozen at a commit for good,
	// which is what the pin is here to avoid. So no journal is no pin.
	if err := j.write(); err != nil {
		log.Printf("plugins: %s: not pinned for its offline update: %v", w.name, err)
		return nil
	}
	// giveUp is the way out of a transaction that got as far as writing
	// package.json and no further: the file back as it was, and the journal
	// called off, or left standing when the file itself won't be written.
	giveUp := func(why error) func(bool) error {
		log.Printf("plugins: %s: not pinned for its offline update: %v", w.name, why)
		if err := edit.WriteAtomic(pjPath, oldPJ); err != nil {
			log.Printf("plugins: %s: package.json was left pinned at %s and couldn't be put back: %v",
				w.name, pinned, err)
			return nil
		}
		j.done()
		return nil
	}
	// Write package.json: the dependency pinned for the run. Nothing of the
	// file is changed when this fails — what it writes is rendered whole and
	// put down through a temp and a rename — so the journal is called off.
	if _, err := setDep(pjPath, w.name, literal, pinned); err != nil {
		log.Printf("plugins: %s: not pinned for its offline update: %v", w.name, err)
		j.done()
		return nil
	}
	// Write bun.lock: the workspaces literal pinned, the packages entry the
	// fetch's own.
	ws, rest, ok := packagesAt(string(oldLock))
	if !ok {
		return giveUp(errors.New("bun.lock has no packages section"))
	}
	ws = strings.Replace(ws, `"`+w.name+`": "`+literal+`"`, `"`+w.name+`": "`+pinned+`"`, 1)
	// an update's dependency is in plugins/bun.lock already: its entry is
	// put at the fetched commit, so the run installs that and not the branch
	entry := fetchedEntry(w.name, rest)
	if entry == "" {
		return giveUp(fmt.Errorf("bun.lock has no entry for %s", w.name))
	}
	rest = strings.Replace(rest, entry, w.lockEntry, 1)
	if err := edit.WriteAtomic(lockPath, []byte(ws+rest)); err != nil {
		return giveUp(err)
	}
	return func(success bool) error {
		if !success {
			// nothing came of the offline run: both files go back as they
			// were, which is what the online retry has to be given
			err := errors.Join(writeBack(pjPath, oldPJ), writeBack(lockPath, oldLock))
			if err == nil {
				j.done()
				return nil
			}
			// the pin stands. It is asked for again through the journal
			// before that online retry reads the files (fromCache), and at
			// every bun run and magpie start after it (unpinLeftover).
			log.Printf("plugins: %s: left at %s for the next run to put back: %v", w.name, pinned, err)
			return err
		}
		// Put the unpinned literals back; the lock's packages entry stays
		// at the fetched commit, as an install leaves it.
		if err := j.undo(); err != nil {
			log.Printf("plugins: %s: still pinned at %s: %v", w.name, pinned, err)
			return fmt.Errorf("the commit it pinned it to is still written in plugins/: %w", err)
		}
		j.done()
		return nil
	}
}

// setDep writes one dependency's literal into a package.json with the rest of
// the file as it is, and only while that dependency still says what from says
// it does: an undo of a pin then changes nothing but its own write and can't
// step on a spec set in the meantime. changed is false for a file that never
// named the dependency, which is an empty transaction rather than a failure.
//
// What's written is rendered whole before it is put down through a temp and a
// rename, so a failure partway leaves the file as it was. installMu held.
func setDep(path, name, from, to string) (changed bool, err error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return false, err
	}
	var m map[string]json.RawMessage
	if json.Unmarshal(b, &m) != nil {
		return false, fmt.Errorf("%s isn't an object", filepath.Base(path))
	}
	var d map[string]string
	switch raw := m["dependencies"]; {
	case raw == nil:
		return false, nil
	case json.Unmarshal(raw, &d) != nil:
		return false, fmt.Errorf("%s's dependencies aren't a list of them", filepath.Base(path))
	case d[name] != from:
		return false, nil
	}
	d[name] = to
	if m["dependencies"], err = json.Marshal(d); err != nil {
		return false, err
	}
	out, err := json.MarshalIndent(m, "", "  ")
	if err != nil {
		return false, err
	}
	if err := edit.WriteAtomic(path, append(out, '\n')); err != nil {
		return false, err
	}
	return true, nil
}

// writeBack is edit.WriteAtomic with the error naming the file it's about.
func writeBack(path string, b []byte) error {
	if err := edit.WriteAtomic(path, b); err != nil {
		return fmt.Errorf("%s couldn't be written back: %w", filepath.Base(path), err)
	}
	return nil
}

// fetchedEntry finds the "<name>": [...] entry of a bun.lock packages map,
// ending at the bracket that closes it rather than the first one met: an
// entry's metadata object can hold an array ("os": ["linux"]), and cutting
// there would write half an entry into plugins/bun.lock and leave the rest of
// the line to be replaced by nothing.
func fetchedEntry(name, packages string) string {
	at := strings.Index(packages, `"`+name+`": [`)
	if at < 0 {
		return ""
	}
	depth, quoted, escaped := 0, false, false
	for i := at; i < len(packages); i++ {
		c := packages[i]
		if escaped {
			escaped = false
			continue
		}
		switch {
		case quoted && c == '\\':
			escaped = true
		case c == '"':
			quoted = !quoted
		case quoted:
			// brackets inside a string are text, not structure
		case c == '[':
			depth++
		case c == ']':
			depth--
			if depth == 0 {
				return packages[at : i+1]
			}
		}
	}
	return ""
}

// packagesKey is a "packages" key at the start of a line, with the
// indentation it is written at.
var packagesKey = lazyre.New(`(?m)^([ \t]*)"packages"[ \t]*:`)

// packagesAt cuts a bun.lock at its packages map: what comes before is the
// workspaces section, where every dependency's spec is written a second time
// and is what an update resolves, and what comes from the key on is what was
// resolved. The first key of that name isn't taken for it: a plugin whose
// package is named "packages" has one inside its own workspaces'
// dependencies, and the file's is the shallowest-indented.
func packagesAt(lock string) (head, rest string, ok bool) {
	at, shallowest := -1, 0
	for _, m := range packagesKey.FindAllStringSubmatchIndex(lock, -1) {
		// m[0] is where the line starts, m[2]:m[3] the indentation before the
		// key, which is how the file's own is told from a dependency of that
		// name written deeper in
		if n := m[3] - m[2]; at < 0 || n < shallowest {
			at, shallowest = m[0], n
		}
	}
	if at < 0 {
		return "", "", false
	}
	return lock[:at], lock[at:], true
}

// in is whether plugins/ has what was wanted.
func (w *wanted) in() bool {
	at := filepath.Join(Dir(), "node_modules", filepath.FromSlash(w.name))
	switch {
	case w.commit != "":
		return SameCommit(w.commit, tagCommit(at))
	case w.version != "":
		v, _ := versionAt(at)
		return v == w.version
	}
	_, err := os.Stat(filepath.Join(at, "package.json"))
	return err == nil
}

// offlineSince is the first Bun with --offline. An older one takes the
// flag for nothing and goes online (1.4.0 does).
const offlineSince = "1.4.1"

func knowsOffline() bool {
	v := BunInUse()
	return v != "" && !update.Newer(offlineSince, v)
}

// fetchFirst has Bun fetch spec into its cache, with nothing of plugins/
// touched and no installMu held; vouched is the tarball to install in
// place of npm's (refuseMalware). The error is final: nothing answered, and
// the cache can't stand in. standing is whether the copy the cache has will
// do then, whatever its version. When Bun was answered and still failed,
// there is no error: the add in plugins/ is made online as it always was,
// where bun.lock may do what the fetch couldn't, and gives the reason.
func fetchFirst(ctx context.Context, bun, spec string, vouched *distTarball, standing bool) (*fetched, error) {
	f := &fetched{ctx: ctx}
	if vouched != nil {
		f.dist = vouched
		return f, f.fetchTarball(bun)
	}
	if IsPath(spec) {
		return f, nil
	}
	got, err := fetchAlone(ctx, bun, spec, nil)
	if err != nil && mirrorBehind(err) {
		own := npmOwn(ctx)
		if got, err = fetchAlone(own, bun, spec, nil); err == nil {
			f.ctx = own
		}
	}
	if IsGit(spec) && KeepsHere(ctx) {
		// which package it is has to be known before it is in plugins/, in
		// place of the one there: one that couldn't be fetched isn't tried
		// there again
		if err == nil {
			err = notHere(ctx, got.pkg)
		}
		if err != nil {
			return f, err
		}
	}
	if err == nil {
		if !IsGit(spec) && got.name != "" && (!testing.Testing() || advisoryInTests) {
			// asked here, so that afterInstall has the answer
			_ = CheckVersion(ctx, got.name, got.version)
		}
		if got.name == "" || !knowsOffline() {
			return f, nil
		}
		return f.want(*got), nil
	}
	if ctx.Err() != nil {
		return f, err
	}
	var ue *BunUnstartableError
	name, version, ours := distWanted(spec)
	if ours && !minAge.MatchString(err.Error()) && !errors.As(err, &ue) {
		t, derr := fetchDist(ctx, name, version)
		f.dist, f.distErr = &t, derr
		if derr == nil {
			f.npm = err
			return f, f.fetchTarball(bun)
		}
	}
	if !unanswered(err) {
		return f, nil
	}
	w := wanted{name: Name(spec), only: err}
	if want := strings.TrimPrefix(strings.TrimPrefix(spec, w.name), "@"); !IsGit(spec) && exactVersion.MatchString(want) {
		w.version = want
	}
	if w.version == "" && !standing {
		if f.distErr != nil {
			err = fmt.Errorf("%w (and from the community repo's dist branch: %w)", err, f.distErr)
		}
		return f, err
	}
	if !knowsOffline() {
		return f, nil
	}
	return f.want(w), nil
}

// fetchTarball is fetchFirst for f.dist, whose bytes are here: what it
// depends on is had of the registry. One that doesn't answer isn't the end
// of it: plugins/ may have all of that already.
func (f *fetched) fetchTarball(bun string) error {
	_, err := fetchAlone(f.ctx, bun, "./dist/"+f.dist.file, f.dist)
	if f.ctx.Err() != nil {
		return err
	}
	if err != nil && !unanswered(err) || !knowsOffline() {
		return nil
	}
	f.want(wanted{name: f.dist.name, version: f.dist.version, only: err})
	return nil
}

// addDist adds the community package npm didn't give: the tarball had
// already, or else had now (installDist). installMu held.
func (f *fetched) addDist(ctx context.Context, bun, name, version string) (string, error) {
	switch {
	case f.dist == nil:
		return installDist(ctx, bun, name, version)
	case f.distErr != nil:
		return f.dist.version, f.distErr
	}
	return f.dist.version, f.dist.add(f.ctx, bun)
}

// goneFrom is whether spec's package is one of plugins/'s whose copy isn't
// there: the one in Bun's cache is as good as any while nothing answers.
func goneFrom(spec string) bool {
	name := Name(spec)
	deps, err := pkgDeps()
	if _, had := deps[name]; err != nil || !had {
		return false
	}
	v, known := installedVersion(name)
	return known && v == ""
}

// unanswered is whether a fetch failed with no answer to go by: a
// connection cut or left silent (downloadCut), or git's failure to reach
// a repository.
func unanswered(err error) bool {
	return downloadCut(err) || bunSays(err, bunGitFailed) || errors.As(err, new(*hostQuiet))
}

// wentSilent is whether Bun, or the git it runs, gave up on a server that
// sent nothing for silentFor, at each try it made, or the server had sent
// nothing for other plugins just before (hostQuiet).
func wentSilent(err error) bool { return bunSays(err, bunSilent) || errors.As(err, new(*hostQuiet)) }

var (
	bunGitFailed = lazyre.New(`(?m)^\s*error: (?:"git [a-z]+" for ".*" failed|git failed with exit code|[A-Za-z]+ (?:cloning|fetching) repository for )`)
	bunSilent    = lazyre.New(`(?m)^\s*(?:error: Timeout downloading (?:package manifest|tarball) |fatal: .*Operation too slow\.)`)
)

// bunSays is whether re is in err or in what any bun run in it said.
func bunSays(err error, re *lazyre.RE) bool {
	return slices.ContainsFunc(bunWords(err), re.MatchString)
}

// bunWords is err's own words and all that each bun run in it said.
func bunWords(err error) []string {
	if err == nil {
		return nil
	}
	out := []string{ansi.ReplaceAllString(err.Error(), "")}
	walkBunRuns(err, func(r *bunRunError) { out = append(out, ansi.ReplaceAllString(r.out, "")) })
	return out
}

// silentFor is how long, in seconds, a server may send nothing before Bun
// gives a request up, and silentAgain how often Bun asks once more: Bun
// has no limit of its own, and waited on a registry that took the ask for
// as long as it was let. Any byte starts the wait again, so a slow one is
// never cut off; git's servers send one every 5 seconds while they pack.
const (
	silentFor   = "60"
	silentAgain = "2"
)

// silenceEnv is what holds a bun that downloads, and the git it runs, to
// silentFor. One env sets already stays the user's.
func silenceEnv(env []string) []string {
	var out []string
	for _, kv := range [][2]string{
		{"BUN_CONFIG_HTTP_IDLE_TIMEOUT", silentFor},
		{"BUN_CONFIG_HTTP_RETRY_COUNT", silentAgain},
		{"GIT_HTTP_LOW_SPEED_LIMIT", "1"},
		{"GIT_HTTP_LOW_SPEED_TIME", silentFor},
	} {
		if !envSet(env, kv[0]) {
			out = append(out, kv[0]+"="+kv[1])
		}
	}
	return out
}

// cacheUse is read-held from a fetch until its package is in plugins/:
// pruneInstallCache, which takes out every version plugins/ doesn't have,
// leaves the cache to the next install meanwhile.
var cacheUse sync.RWMutex

// fetchPrefix starts the name of each folder a fetch is made in, beside
// Bun's cache; the pid of the magpie that made it follows.
const fetchPrefix = "fetch-"

// fetchDirs are this magpie's fetch folders in use; fetchDirsMu is held
// while one is made or left ones are looked for, so that a new one isn't
// taken for left.
var (
	fetchDirsMu sync.Mutex
	fetchDirs   = map[string]bool{}
)

func dropFetchDir(dir string) {
	fetchDirsMu.Lock()
	defer fetchDirsMu.Unlock()
	_ = os.RemoveAll(dir)
	delete(fetchDirs, dir)
}

// fetchAlone adds what (a spec, or t's tarball) with bun in a folder of
// its own, which is taken away again, and says what came: Bun's cache has
// it then, and all it depends on. The folder has the settings plugins/ has
// for Bun, so it is asked of the same registry, as the same user; it is
// the user's alone for that, as they can have a token in them. Scripts
// aren't run here. Nothing said, and no error, is a folder that couldn't
// be made: there was no fetch.
func fetchAlone(ctx context.Context, bun, what string, t *distTarball) (*wanted, error) {
	sweepFetches()
	dir, err := fetchDir(t)
	if err != nil {
		log.Printf("plugins: %s is fetched in plugins/ itself: %v", what, err)
		return &wanted{}, nil
	}
	defer dropFetchDir(dir)
	from := what
	if t != nil {
		from = t.name // what it depends on is the registry's
	}
	if err := askHost(ctx, from, Name(from), func() error {
		host := downloadHost(ctx, from)
		defer downloading(ctx, from, host)()
		err := bunAddIn(ctx, bun, dir, what)
		if wentSilent(err) {
			return &silentAt{err, silentHost(ctx, host, err)}
		}
		return err
	}); err != nil {
		return nil, err
	}
	var pj struct {
		Dependencies map[string]string `json:"dependencies"`
	}
	b, err := os.ReadFile(filepath.Join(dir, "package.json"))
	if err != nil || json.Unmarshal(b, &pj) != nil || len(pj.Dependencies) != 1 {
		return &wanted{}, nil
	}
	w := &wanted{}
	for w.name = range pj.Dependencies {
	}
	w.pkg = w.name
	at := filepath.Join(dir, "node_modules", filepath.FromSlash(w.name))
	if IsGit(what) {
		w.commit = tagCommit(at)
		if w.commit != "" {
			w.lockEntry = fetchedEntry(w.name, fetchLockPackages(dir))
		}
	} else {
		w.version, _ = versionAt(at)
	}
	if w.version == "" && w.commit == "" {
		return &wanted{pkg: w.pkg}, nil
	}
	return w, nil
}

// fetchLockPackages reads the packages part of the bun.lock bun wrote in a
// fetch folder, so the offline install in plugins/ can name the exact commit
// and integrity the fetch put in Bun's cache.
func fetchLockPackages(dir string) string {
	b, err := os.ReadFile(filepath.Join(dir, "bun.lock"))
	if err != nil {
		return ""
	}
	_, rest, _ := packagesAt(string(b))
	return rest
}

// fetchDir makes the folder of a fetch: plugins/'s own settings for Bun,
// none of its packages, and t's tarball where t is what is fetched.
func fetchDir(t *distTarball) (dir string, err error) {
	root := appdir.Runtime("bun")
	if err := os.MkdirAll(root, 0o755); err != nil {
		return "", err
	}
	fetchDirsMu.Lock()
	if dir, err = os.MkdirTemp(root, fetchPrefix+strconv.Itoa(os.Getpid())+"-"); err == nil { // 0700
		fetchDirs[dir] = true
	}
	fetchDirsMu.Unlock()
	if err != nil {
		return "", err
	}
	defer func(made string) {
		if err != nil {
			dropFetchDir(made)
		}
	}(dir)
	// what plugins/'s package.json says besides its packages: overrides,
	// resolutions
	pj := map[string]json.RawMessage{}
	if b, err := os.ReadFile(filepath.Join(Dir(), "package.json")); err == nil {
		_ = json.Unmarshal(b, &pj)
	}
	for _, k := range []string{"dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "patchedDependencies", "workspaces", "scripts"} {
		delete(pj, k)
	}
	b, err := json.Marshal(pj)
	if err != nil {
		return "", err
	}
	if err := os.WriteFile(filepath.Join(dir, "package.json"), b, 0o600); err != nil {
		return "", err
	}
	es, err := os.ReadDir(Dir())
	if err != nil && !os.IsNotExist(err) {
		return "", err
	}
	for _, e := range es {
		n := e.Name()
		if n != ".npmrc" && n != "bunfig.toml" && n != ".env" && !strings.HasPrefix(n, ".env.") {
			continue
		}
		b, err := os.ReadFile(filepath.Join(Dir(), n))
		if err != nil {
			return "", err
		}
		if err := os.WriteFile(filepath.Join(dir, n), b, 0o600); err != nil {
			return "", err
		}
	}
	if t != nil {
		if err := os.Mkdir(filepath.Join(dir, "dist"), 0o700); err != nil {
			return "", err
		}
		if err := os.WriteFile(filepath.Join(dir, "dist", t.file), t.b, 0o600); err != nil {
			return "", err
		}
	}
	return dir, nil
}

// cloneName is the name Bun has git clone a repository, or check one out,
// under in the install cache, till it is whole. It is made afresh each
// time, so nothing uses one that was left, or takes it out.
var cloneName = lazyre.New(`\.[0-9a-fA-F]+-[0-9a-fA-F]+\.tmp`)

// dropClone takes out the clone or checkout at d, with the lock git has
// beside a checkout while it writes it, and says whether there was any of
// it.
func dropClone(d string) (was bool) {
	for _, p := range []string{d, d + ".index.lock"} {
		if _, err := os.Lstat(p); err == nil {
			was = true
			_ = os.RemoveAll(p)
		}
	}
	return was
}

// dropClones takes out the unfinished clones named in args, the command
// lines of what was ended with a bun run: no other install's. git takes its
// own away when it is asked to end, but gets no time to on Linux, where Bun
// has the kernel kill it once Bun is dead, nor on Windows (#11418).
func dropClones(args []string) {
	var dirs []string
	for _, a := range args {
		if name := cloneName.FindString(a); name != "" {
			dirs = append(dirs, filepath.Join(installCacheDir(), name))
		}
	}
	// looked at again till all are gone: git may be ending still
	for until := time.Now().Add(5 * time.Second); len(dirs) > 0 && time.Now().Before(until); time.Sleep(50 * time.Millisecond) {
		left := false
		for _, d := range dirs {
			left = dropClone(d) || left
		}
		if !left {
			return
		}
	}
}

// sweepClones takes out the unfinished clones left with nobody to take
// them out: magpie or Bun crashed, or was killed. The install cache is
// magpie's own, and in it one is known by Bun's name for it and by what git
// put there (gitMade), not by its age alone. One that a running process
// names is in use, and all are when who runs can't be told.
func sweepClones() {
	root := installCacheDir()
	es, _ := os.ReadDir(root)
	var left []string
	for _, e := range es {
		if !e.IsDir() || cloneName.FindString(e.Name()) != e.Name() {
			continue
		}
		d := filepath.Join(root, e.Name())
		if fi, err := e.Info(); err == nil && time.Since(fi.ModTime()) > fetchLeft && gitMade(d) {
			left = append(left, d)
		}
	}
	if len(left) == 0 {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	ps, err := proc.Family(ctx)
	if err != nil {
		return
	}
	for _, d := range left {
		if !slices.ContainsFunc(ps, func(p proc.Kin) bool { return strings.Contains(p.Args, filepath.Base(d)) }) {
			dropClone(d)
		}
	}
}

// gitMade says whether d is a clone (a bare repository), or a package
// checked out (all of it, or git's lock is still beside it), or was to be
// one and has nothing in it.
func gitMade(d string) bool {
	for _, p := range []string{filepath.Join(d, "objects"), filepath.Join(d, "package.json"), d + ".index.lock"} {
		if _, err := os.Lstat(p); err == nil {
			return true
		}
	}
	es, err := os.ReadDir(d)
	return err == nil && len(es) == 0
}

// fetchLeft is how old a fetch's folder, or a clone's, is taken for left
// behind at, whoever made it.
const fetchLeft = 24 * time.Hour

// sweepFetches takes out the fetch folders a magpie that crashed, or was
// killed, left: they can hold a registry's token. The clones it left go
// too, unless an install is running.
func sweepFetches() {
	fetchDirsMu.Lock()
	defer fetchDirsMu.Unlock()
	root := appdir.Runtime("bun")
	es, err := os.ReadDir(root)
	if err != nil {
		return
	}
	running := false
	for _, e := range es {
		rest, ok := strings.CutPrefix(e.Name(), fetchPrefix)
		if !ok || !e.IsDir() {
			continue
		}
		dir := filepath.Join(root, e.Name())
		p, _, _ := strings.Cut(rest, "-")
		pid, err := strconv.Atoi(p)
		used := err == nil && pidAlive(pid)
		if pid == os.Getpid() {
			used = fetchDirs[dir]
		} else if fi, err := e.Info(); err == nil && time.Since(fi.ModTime()) > fetchLeft {
			used = false
		}
		if !used {
			_ = os.RemoveAll(dir)
		}
		running = running || used
	}
	if !running {
		sweepClones()
	}
}

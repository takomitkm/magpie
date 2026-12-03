//go:build windows && !nogui

package gui

import (
	"testing"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

// The screen coming back, and only that, draws magpie's windows again: an
// unlock, or the display on after it was off. Windows says the display is
// on when the watch is registered; that is no change.
func TestScreenBackFrom(t *testing.T) {
	displayOff.Store(false)
	t.Cleanup(func() { displayOff.Store(false) })
	display := func(state uint32, guid windows.GUID) string {
		s := powerBroadcastSetting{PowerSetting: guid, DataLength: 4, Data: state}
		return screenBackFrom(wmPowerBroadcast, pbtPowerSettingChange, uintptr(unsafe.Pointer(&s)))
	}
	other := windows.GUID{Data1: 1}
	for _, c := range []struct {
		name, want string
		got        func() string
	}{
		{"unlocked", "the session was unlocked", func() string { return screenBackFrom(wmWTSSessionChange, wtsSessionUnlock, 0) }},
		{"locked", "", func() string { return screenBackFrom(wmWTSSessionChange, 0x7, 0) }},
		{"on when registered", "", func() string { return display(1, guidConsoleDisplayState) }},
		{"off", "", func() string { return display(0, guidConsoleDisplayState) }},
		{"another setting's on", "", func() string { return display(1, other) }},
		{"dimmed", "", func() string { return display(2, guidConsoleDisplayState) }},
		{"on after off", "the display came on", func() string { return display(1, guidConsoleDisplayState) }},
		{"on again", "", func() string { return display(1, guidConsoleDisplayState) }},
		{"another power event", "", func() string { return screenBackFrom(wmPowerBroadcast, 0x7, 0) }},
	} {
		if got := c.got(); got != c.want {
			t.Errorf("%s: %q, want %q", c.name, got, c.want)
		}
	}
}

// The app's interceptor hands an unlock on and still lets the screens'
// own handling see every message.
func TestAppWndProcSaysTheScreenIsBack(t *testing.T) {
	var said []string
	back := func(why string) { said = append(said, why) }
	was := screenBack.Load()
	screenBack.Store(&back)
	t.Cleanup(func() { screenBack.Store(was) })
	appWndProc(0, wmWTSSessionChange, wtsSessionUnlock, 0)
	appWndProc(0, wmWTSSessionChange, 0x7, 0)
	if len(said) != 1 || said[0] != "the session was unlocked" {
		t.Fatalf("said %q, want one unlock", said)
	}
}

// The app's interceptor hands an activation on: only WA_ACTIVE or
// WA_CLICKACTIVE draw, and not while a mend is on.
func TestAppWndProcHandlesWindows(t *testing.T) {
	fired := make(chan struct{}, 10)
	mend := func() { fired <- struct{}{} }
	was := activateMend.Load()
	activateMend.Store(&mend)
	t.Cleanup(func() { activateMend.Store(was) })

	// waActive and waClickActive bring a window to front, one mend each;
	// a mend holds the next off for redrawGap, so they come one at a time.
	for _, activate := range []uintptr{waActive, waClickActive} {
		appWndProc(0, wmActivate, activate, 0)
		select {
		case <-fired:
		default:
			t.Fatal("want a mend")
		}
		waitHoldoff(t)
	}
	// waInactive and a menu's waDefault don't.
	appWndProc(0, wmActivate, waInactive, 0)
	appWndProc(0, wmActivate, waDefault, 0)
	select {
	case <-fired:
		t.Fatal("mend fired for waInactive or waDefault")
	default:
	}
	// While one mend is on, another activation is held off.
	mending.Store(true)
	appWndProc(0, wmActivate, waActive, 0)
	select {
	case <-fired:
		t.Fatal("mend fired while mending was on")
	default:
	}
	mending.Store(false)
}

// The low word is what WM_ACTIVATE's wParam carries; the high word is
// Windows' activation state flags and must not break the test —
// WM_ACTIVATE also arrives with the low word alone, and with a high
// word set. A condition written wParam == waActive (no mask) would pass
// the plain activations and break here; mask-matching must not.
func TestAppWndProcMatchesTheLowWordMask(t *testing.T) {
	fired := make(chan struct{}, 10)
	mend := func() { fired <- struct{}{} }
	was := activateMend.Load()
	activateMend.Store(&mend)
	t.Cleanup(func() { activateMend.Store(was) })

	// high word set: still a bring-to-front, must draw
	appWndProc(0, wmActivate, waActive|(1<<16), 0)
	select {
	case <-fired:
	default:
		t.Fatal("high-word activation should still draw")
	}
	waitHoldoff(t)

	// the other bring-to-front kind with a high word set
	appWndProc(0, wmActivate, waClickActive|(1<<16), 0)
	select {
	case <-fired:
	default:
		t.Fatal("high-word click activation should still draw")
	}
	waitHoldoff(t)

	// an inactive activation with the top half set is still inactive
	appWndProc(0, wmActivate, waInactive|(1<<16), 0)
	select {
	case <-fired:
		t.Fatal("high-word inactive activation drew")
	default:
	}
}

// waitHoldoff waits until a mend is no longer holding another off, so
// tests that fire several activations don't fight the production holdoff.
func waitHoldoff(t *testing.T) {
	for i := 0; i < 200 && mending.Load(); i++ {
		time.Sleep(10 * time.Millisecond)
	}
	if mending.Load() {
		t.Fatal("the holdoff never released")
	}
}

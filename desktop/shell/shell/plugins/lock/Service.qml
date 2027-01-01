import QtQuick
import qs.Ui
import Quickshell
import Quickshell.Io
import Quickshell.Services.Pam
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import "FingerprintModel.js" as FingerprintModel

Item {
  id: root

  property var shell: null
  property string omarchyPath: ""

  readonly property string home: Quickshell.env("HOME")
  readonly property string stateHome: home + "/.local/state"
  readonly property string userName: Quickshell.env("USER") || Quickshell.env("LOGNAME")
  readonly property string currentBackgroundLink: stateHome + "/omarchy/current/background"

  property bool lockRequested: false
  property bool pendingSessionLock: false
  // Session lock attempts Quickshell refused in a row (requestSessionLock).
  property int sessionLockRefusals: 0
  property bool authenticatingPassword: false
  property bool fingerprintAuthenticating: false
  property bool passwordPamConfigured: false
  // Security › Require PIN on wake (shell.json security.requirePin, true
  // unless set to false). Off, no session lock is taken: a lock request (Power,
  // the idle lock, the Smart Cover, the menu's Lock, a suspend) is answered
  // "ok" and status reports it "secure", the state the user chose, so
  // omarchy-powerd darkens, holds input and sleeps as usual and a wake lights
  // the desktop. The session also starts without the lock. The PIN itself
  // stays as it is (Sign-in); SSH and serial do not use it.
  readonly property bool requirePin: {
    var security = shell && shell.shellConfig && shell.shellConfig.security
    return !(security && security.requirePin === false)
  }
  // The user's shell.json is read: until then requirePin is the default, so
  // the session's start waits for it (behind Labwc's startup cover).
  readonly property bool userConfigKnown: shell ? shell.userConfigLoaded === true : false
  onUserConfigKnownChanged: takeStartLock()
  // Turning Require PIN on wake off asks for the current PIN first, on the
  // lock screen's own PIN entry: Settings asks requestPinOff(), the session
  // locks, and only an unlock by PIN (not a fingerprint) turns the setting
  // off. A wrong PIN changes nothing and counts as on any lock (the failed
  // attempts, pam_faillock); the lock ending any other way drops the request.
  property bool pinOffPending: false
  // Settings › Lock & PIN › Change PIN, on the same PIN entry: Settings asks
  // requestPinChange(), the session locks and asks for the current PIN (the
  // lock's own PAM check: its failed-attempt count and pam_faillock), then for
  // a new PIN and for the new PIN again. /usr/lib/omarchy-a/pin-change
  // (pkexec) checks the current PIN once more and replaces the installer's
  // hash; then the session unlocks. Cancel keeps the PIN. A blank screen or
  // any lock request ends the change, so a verified PIN never waits on a
  // dark tablet for someone else's new one. The PINs are kept here only until
  // the helper has them, and never logged.
  // "", "current", "new" or "repeat".
  property string pinChangeStep: ""
  property string pinChangeCurrent: ""
  property string pinChangeNew: ""
  // Orchard: greetd logs the tablet in without a prompt and the session starts
  // locked (arch-ipad-login-session sets OMARCHY_START_LOCKED). The lock is
  // taken as soon as its PIN check is known; Labwc's startup cover lifts only
  // once the lock is drawn, so nothing of the desktop is seen before the PIN.
  // Without a PIN check the lock cannot be taken and the cover stays: closed,
  // never open.
  readonly property bool startLocked: Quickshell.env("OMARCHY_START_LOCKED") === "1"
  property bool startLockTaken: false
  property bool startupLifted: false
  // Nothing of the start is left to draw: the lock is on the screen, or none is
  // due (no PIN required, a reload). shell.qml then loads the other plugins.
  readonly property bool startSettled: startupLifted || (startLockTaken && !lockRequested)
  // Orchard: the lock a new install first starts with stays lit for ten minutes,
  // so the first sight of the system is not a panel going dark after 30 s. It
  // lasts until the first unlock, which leaves a mark in the state directory.
  readonly property string firstLockMark: stateHome + "/omarchy/first-lock-done"
  readonly property int firstLockMs: 600000
  property bool firstLock: false
  onFirstLockChanged: if (firstLock && lockRequested) armBlankTimer()
  readonly property var idleService: shell ? shell.firstPartyServiceFor("omarchy.idle") : null
  readonly property bool stayAwake: idleService ? idleService.stayAwake === true : false
  readonly property var notificationService: shell ? shell.firstPartyServiceFor("omarchy.notifications") : null
  readonly property bool focusMode: notificationService ? notificationService.doNotDisturb === true : false
  property bool fingerprintConfigured: false
  property int fingerprintUnreachedStreak: 0
  property bool fingerprintAttemptReachedDevice: false
  property bool fingerprintAttemptFastError: false
  property double fingerprintAttemptPromptedAtMs: 0
  property double fingerprintLastNudgeMs: 0
  property double fingerprintLastSettleMs: 0
  property double fingerprintResumedAtMs: 0
  property int fingerprintProbeStreak: 0
  // While the lock has the displays off no new attempt starts, so the reader
  // isn't held awake all night; any wake starts it again.
  property bool fingerprintPaused: false
  // The sleep watch is stopped while paused, so a sleep seen after the
  // pre-suspend lock request is marked here instead.
  property bool fingerprintSleptWhilePaused: false
  // When the armed retry is due, so time spent blank counts toward it.
  property double fingerprintRetryDueMs: 0
  // The backoff the armed retry was set to; a wake shortens the timer to the
  // remaining wait, so the input guard reads the tier from here instead.
  property int fingerprintRetryBackoffMs: 0
  // Outputs the lock last saw, so only a display arriving counts as a wake.
  property int knownScreenCount: 0
  property bool previewVisible: false
  property string enteredPassword: ""
  property string pendingPassword: ""
  property string failureMessage: ""
  property int failedAttempts: 0
  // One PIN attempt counts once: its PamContext can signal both onError and
  // onCompleted for the same failure (as the fingerprint path notes).
  property bool passwordAttemptOpen: false
  property string backgroundPath: ""
  property string videoPosterPath: ""
  // The wallpaper file's mtime and size. The lock caches its wallpaper by
  // version, so a file overwritten in place must bump the version too.
  property string backgroundSignature: ""
  property string lastEvent: "init"
  property string lastEventAt: ""
  readonly property bool videoBackground: Util.isVideoPath(backgroundPath)
  property bool strandedLock: false
  property bool strandedLockResolved: false

  readonly property bool locked: lockRequested || sessionLock.locked || sessionLock.secure

  // A reload (a shell file changed: an update of the package) destroys the
  // session lock without unlocking it, which the compositor takes for a
  // protocol error: it disconnects the shell and the session stays locked with
  // nothing to unlock it (Labwc; Hyprland shows its crashed-lock fallback).
  // So the shell does not watch its files while locked, and reloads once
  // after the unlock if any of them changed meanwhile.
  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") || "/tmp"
  readonly property string reloadStampPath: runtimeDir + "/omarchy-shell-reload-stamp"
  property bool reloadsHeld: false
  onLockedChanged: holdReloads(locked)

  function holdReloads(hold) {
    if (hold === reloadsHeld) return
    reloadsHeld = hold
    Quickshell.watchFiles = !hold
    if (hold) reloadStamp.running = true
    else changedWhileLocked.running = true
  }

  Process {
    id: reloadStamp
    command: ["sh", "-c", ": > \"$1\"", "sh", root.reloadStampPath]
  }

  Process {
    id: changedWhileLocked
    // ctime: a package's files keep their build-time mtime when installed.
    command: ["sh", "-c", "[ -e \"$2\" ] && find \"$1\" -cnewer \"$2\" -print -quit 2>/dev/null", "sh", Quickshell.shellDir, root.reloadStampPath]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (String(text || "").trim() === "" || root.currentlyLocked()) return
        root.logEvent("reload: shell files changed while locked")
        Quickshell.reload(false)
      }
    }
  }

  // Decisions read the lock state afresh. A property binding that missed a change
  // notification once reported locked after an unlock, and a lock request before
  // suspend then took that for done and never locked the session.
  function currentlyLocked() {
    return lockRequested || sessionLock.locked || sessionLock.secure
  }
  readonly property bool authenticating: authenticatingPassword || fingerprintAuthenticating
  // A prompt clears the unavailable notice before the attempt finishes.
  readonly property bool fingerprintUnavailable: FingerprintModel.isUnavailable(fingerprintProbeStreak) || (fingerprintConfigured && (!fingerprintAttemptReachedDevice || fingerprintAttemptFastError) && FingerprintModel.isUnavailable(fingerprintUnreachedStreak))

  function realScreenCount() {
    var screens = Quickshell.screens || []
    var count = 0

    for (var i = 0; i < screens.length; i++) {
      var screen = screens[i]
      if (screen && screen.name && screen.width > 0 && screen.height > 0) count += 1
    }

    return count
  }

  function hasRealScreen() {
    return realScreenCount() > 0
  }

  // Asked of the compositor at once, on the next turn of the event loop:
  // omarchy-powerd holds every input device and keeps the panel dark until
  // the lock holds, so each moment here is a moment the tablet takes no input.
  // (A fixed 500 ms wait came before every lock, with no reason recorded; a
  // screen that is missing or in flux is waited for below, and a refusal is
  // asked again.)
  function queueSessionLock() {
    pendingSessionLock = true
    sessionLockRefusals = 0
    pendingSessionLockTimer.interval = pendingSessionLockTimer.screenMs
    if (!pendingSessionLockTimer.running) pendingSessionLockTimer.start()
    Qt.callLater(root.requestSessionLock)
  }

  function requestSessionLock() {
    if (!lockRequested || sessionLock.locked || sessionLock.secure) return

    if (!hasRealScreen()) {
      if (!pendingSessionLock || lastEvent !== "lock-pending: no-real-screen") logEvent("lock-pending: no-real-screen")
      pendingSessionLock = true
      pendingSessionLockTimer.interval = pendingSessionLockTimer.screenMs
      if (!pendingSessionLockTimer.running) pendingSessionLockTimer.start()
      return
    }

    sessionLock.locked = true
    // Quickshell takes the lock at once or not at all. When it cannot (no
    // ext-session-lock global yet, no lock surface, another lock of this
    // process still held) it logs why and gives up without lockStateChanged,
    // so nothing else would ever ask again: the request stayed with no lock
    // and no lock screen while status said locked, and every later lock
    // (powerd's included) took it for one in progress and failed waiting for
    // "secure". Read the answer back and keep asking until it holds.
    if (sessionLock.locked) {
      pendingSessionLock = false
      pendingSessionLockTimer.stop()
      sessionLockRefusals = 0
      return
    }
    sessionLockRefusals += 1
    // Quickshell logs each refusal itself; keep this log to the first ones.
    if (sessionLockRefusals <= 3 || sessionLockRefusals % 30 === 0) logEvent("lock-pending: refused attempt=" + sessionLockRefusals)
    pendingSessionLock = true
    pendingSessionLockTimer.interval = pendingSessionLockTimer.refusedMs
    if (!pendingSessionLockTimer.running) pendingSessionLockTimer.start()
  }

  // A lock asked for again while the earlier request has no session lock yet:
  // try now instead of taking the earlier request for done.
  function retrySessionLock() {
    if (!lockRequested || sessionLock.locked || sessionLock.secure) return
    pendingSessionLock = true
    if (!pendingSessionLockTimer.running) pendingSessionLockTimer.start()
    requestSessionLock()
  }

  // What the lock really is: "unlocked"; "requested" (no session lock yet, the
  // desktop can still be seen); "locking" (asked of the compositor, not yet
  // confirmed); "secure" (the compositor hides the session).
  function lockState() {
    if (sessionLock.secure) return "secure"
    if (sessionLock.locked) return "locking"
    if (lockRequested) return "requested"
    return "unlocked"
  }

  // ext-session-lock outlives its client, and a restart carries no lock over, so
  // a session locked this early may be an orphan behind Hyprland's failsafe. It
  // may also be another shell's live lock, which Hyprland would let this one
  // take over and then strand on exit, so the helper answers undetermined while
  // another locker runs. Outputs are often still absent here, so ask until the
  // answer means something.
  function checkStrandedLock() {
    if (strandedLockResolved || strandedLockCheckProc.running) return

    // A lock this shell took is nobody's orphan.
    if (currentlyLocked()) {
      strandedLockResolved = true
      return
    }

    if (!Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE")) {
      strandedLockResolved = true
      return
    }
    strandedLockCheckProc.running = true
  }

  function recoverStrandedLock() {
    if (!strandedLock || currentlyLocked() || !passwordPamConfigured || !root.requirePin) return

    strandedLock = false
    logEvent("lock-stranded: recovering")
    beginLock()
  }

  // Watch the link and its current target, including an overwrite in place.
  // Never preload the wallpaper into a FileView just to watch its metadata.
  FileView {
    path: root.stateHome + "/omarchy/current"
    preload: false
    watchChanges: true
    onFileChanged: { reload(); root.refreshBackground() }
  }
  FileView {
    path: root.backgroundPath
    preload: false
    watchChanges: true
    onFileChanged: { reload(); root.refreshBackground() }
  }
  function refreshBackground() {
    if (readlinkProc.running) readlinkProc.pending = true
    else readlinkProc.running = true
  }

  function refreshPoster() {
    if (!root.videoBackground) {
      root.videoPosterPath = ""
      return
    }
    if (posterProc.running) return
    posterProc.sourcePath = root.backgroundPath
    posterProc.running = true
  }

  function refreshFingerprintStatus() {
    fingerprintConfig.reload()
    fingerprintConfig.text()
  }
  FileView {
    id: fingerprintConfig
    path: "/etc/pam.d/omarchy-lock-fingerprint"
    printErrors: false
    preload: false
    // An enrollment change can happen outside the shell. Only ask fprintd
    // on machines configured to use it.
    onLoaded: if (!fingerprintCheckProc.running) fingerprintCheckProc.running = true
    onLoadFailed: function(error) {
      root.applyFingerprintProbe(error === FileViewError.FileNotFound ? "no" : "")
    }
  }

  // Only definitive enrollment results may disable authentication.
  function applyFingerprintProbe(text) {
    var status = FingerprintModel.classifyProbe(text)
    if (status === "unknown") {
      if (fingerprintConfigured) return
      fingerprintProbeStreak += 1
      if (lockRequested) {
        fingerprintRecheckTimer.interval = FingerprintModel.retryDelayMs(fingerprintProbeStreak)
        fingerprintRecheckTimer.restart()
      }
      return
    }
    fingerprintProbeStreak = 0
    fingerprintRecheckTimer.stop()
    fingerprintConfigured = status === "yes"
    if (lockRequested && fingerprintConfigured) {
      // A pending retry already owns the next attempt.
      if (!fingerprintRetryTimer.running) startFingerprint()
    } else if (!fingerprintConfigured) {
      // abort() delivers no completion signal, so close the attempt here
      // too; settle returns before arming a retry while unconfigured.
      if (fingerprintPam.active) fingerprintPam.abort()
      settleFingerprintAttempt()
      fingerprintRetryTimer.stop()
    }
  }

  function logEvent(event) {
    lastEvent = event
    lastEventAt = new Date().toISOString()
    console.log("omarchy lock " + lastEventAt + " " + event)
  }

  function resetAuthenticationState() {
    enteredPassword = ""
    pendingPassword = ""
    failureMessage = ""
    failedAttempts = 0
    authenticatingPassword = false
    fingerprintAuthenticating = false
    fingerprintUnreachedStreak = 0
    fingerprintAttemptFastError = false
    fingerprintAttemptPromptedAtMs = 0
    fingerprintLastNudgeMs = 0
    fingerprintLastSettleMs = 0
    fingerprintResumedAtMs = 0
    fingerprintProbeStreak = 0
    fingerprintPaused = false
    fingerprintSleptWhilePaused = false
    fingerprintRecheckTimer.stop()
    fingerprintRetryTimer.stop()
    fingerprintReachTimer.stop()
    fingerprintResumeTimer.stop()
    if (passwordPam.active) passwordPam.abort()
    if (fingerprintPam.active) fingerprintPam.abort()
  }

  // ALWAYS: lock even without Require PIN on wake (Change PIN asks for the
  // PIN on the lock screen all the same).
  function beginLock(always) {
    if (!root.requirePin && !always) return false
    if (!passwordPamConfigured) {
      logEvent("lock-denied: missing-pam")
      return false
    }

    resetAuthenticationState()
    homeBeforeLock = isOnHomeScreen()
    lockRequested = true
    armBlankTimer()
    logEvent("lock-requested")
    queueSessionLock()

    Qt.callLater(function() {
      root.refreshFingerprintStatus()
    })

    return true
  }

  // Settings › Lock & PIN › Require PIN on wake, switched off. With no PIN
  // check there is no PIN to ask and nothing a lock could protect.
  function requestPinOff() {
    if (!root.requirePin) return "ok"
    if (!passwordPamConfigured) {
      root.applyPinOff()
      return "ok"
    }
    if (root.currentlyLocked()) return "locked"
    if (!beginLock()) return "failed"
    root.pinOffPending = true
    logEvent("pin-off: asking for the PIN")
    return "asked"
  }

  // Settings › Lock & PIN › Change PIN.
  function requestPinChange() {
    if (!passwordPamConfigured) return "unavailable"
    if (root.currentlyLocked()) return "locked"
    if (!beginLock(true)) return "failed"
    root.pinChangeStep = "current"
    logEvent("pin-change: asking for the current PIN")
    return "asked"
  }

  function endPinChange() {
    root.pinChangeStep = ""
    root.pinChangeCurrent = ""
    root.pinChangeNew = ""
    pinChangeProc.secret = ""
  }

  // Cancel before the current PIN is in: the lock stays, as any lock (or,
  // without Require PIN on wake, the desktop comes back). After it: nothing
  // changes and the desktop comes back.
  function cancelPinChange() {
    if (root.pinChangeStep === "" || pinChangeProc.running) return
    var verified = root.pinChangeStep !== "current"
    endPinChange()
    root.enteredPassword = ""
    root.failureMessage = ""
    logEvent("pin-change: cancelled")
    if (verified || !root.requirePin) root.finishUnlock()
    else root.startFingerprint()
  }

  // The new PIN, then the new PIN again: checked here, no PAM.
  function submitNewPin(pin) {
    runWake()
    root.failureMessage = ""
    if (!/^[0-9]{6}$/.test(pin)) {
      root.failureMessage = I18n.t("lock.pinSixDigits", "The PIN has 6 digits")
      return
    }
    if (root.pinChangeStep === "new") {
      root.pinChangeNew = pin
      root.pinChangeStep = "repeat"
      return
    }
    if (pin !== root.pinChangeNew) {
      root.pinChangeNew = ""
      root.pinChangeStep = "new"
      root.failureMessage = I18n.t("lock.pinsDiffer", "The PINs did not match")
      return
    }
    root.authenticatingPassword = true
    pinChangeProc.secret = root.pinChangeCurrent + "\n" + root.pinChangeNew + "\n"
    pinChangeProc.running = true
  }

  function finishPinChange(exitCode) {
    root.authenticatingPassword = false
    if (!root.lockRequested || root.pinChangeStep !== "repeat") return
    if (exitCode === 0) {
      logEvent("pin-change: PIN changed")
      endPinChange()
      root.finishUnlock()
      Quickshell.execDetached(["omarchy-notification-send", "-g", "󰌆", I18n.t("lock.pinChanged", "PIN changed")])
      return
    }
    // The helper read the current PIN as wrong (3) or could not write the new
    // one: ask again from the step that failed.
    logEvent("pin-change: not changed, exit " + exitCode)
    root.pinChangeNew = ""
    if (exitCode === 3) {
      root.pinChangeCurrent = ""
      root.pinChangeStep = "current"
    } else {
      root.pinChangeStep = "new"
    }
    root.failureMessage = I18n.t("lock.pinNotChanged", "The PIN was not changed")
  }

  function applyPinOff() {
    root.pinOffPending = false
    if (!shell || typeof shell.mutateShellConfig !== "function") return
    shell.mutateShellConfig(function(config) {
      if (!config.security || typeof config.security !== "object") config.security = {}
      config.security.requirePin = false
    })
    logEvent("pin-off: PIN confirmed, no PIN on wake")
  }

  property bool homeBeforeLock: false

  function isOnHomeScreen() {
    var list = ToplevelManager.toplevels ? ToplevelManager.toplevels.values : null
    if (!list || list.length === 0) return false
    for (var i = 0; i < list.length; i++) {
      if (list[i] && !list[i].minimized) return false
    }
    return true
  }

  function finishUnlock() {
    if (!root.currentlyLocked()) return

    var returnHome = homeBeforeLock
    homeBeforeLock = false
    lockRequested = false
    pendingSessionLock = false
    pendingSessionLockTimer.stop()
    resetAuthenticationState()
    idleBlankTimer.stop()
    sessionLock.locked = false
    if (returnHome) Quickshell.execDetached(["labwc", "--home"])
    root.pinOffPending = false
    root.endPinChange()
    logEvent("unlocked")
    if (firstLock) {
      firstLock = false
      firstLockDone.running = true
    }
    if (!unlockedProcess.running) unlockedProcess.running = true
    runWake()
  }

  function armBlankTimer(delayMs) {
    var interval = delayMs || idleBlankTimer.idleMs
    idleBlankTimer.interval = firstLock ? Math.max(interval, firstLockMs) : interval
    idleBlankTimer.armedAt = Date.now()
    idleBlankTimer.restart()
  }

  // Taps and keys on the lock screen. On the tablet they never turn a dark
  // panel back on (Home and Power do); while it is lit they count as activity.
  function runInputWake() {
    if (Quickshell.env("OMARCHY_TOUCH_MODE") !== "1") { runWake(); return }
    if (!inputWakeCheck.running) inputWakeCheck.running = true
  }

  function runWake() {
    if (!wakeProcess.running) wakeProcess.running = true
    if (lockRequested) armBlankTimer()
    resumeFingerprint()
    nudgeFingerprint()
  }

  // An attempt already running is left to finish under its own timeouts, so
  // a slow claim still completes; only the next one waits for a wake.
  function pauseFingerprint() {
    if (fingerprintPaused) return
    fingerprintPaused = true
    fingerprintRetryTimer.stop()
  }

  // The retry keeps whatever backoff was armed, counting the time spent blank,
  // so a failing reader still gets its idle window; after a sleep it recovers
  // at once, as the sleep watch does.
  function resumeFingerprint() {
    if (!fingerprintPaused) return
    fingerprintPaused = false
    if (fingerprintSleptWhilePaused) {
      fingerprintSleptWhilePaused = false
      noteFingerprintResumed()
      fingerprintRetryBackoffMs = FingerprintModel.MATCH_RETRY_MS
      fingerprintRetryTimer.interval = FingerprintModel.MATCH_RETRY_MS
    } else {
      fingerprintRetryTimer.interval = Math.max(FingerprintModel.MATCH_RETRY_MS, fingerprintRetryDueMs - Date.now())
    }
    if (lockRequested && fingerprintConfigured && !fingerprintAuthenticating) fingerprintRetryTimer.restart()
  }

  // A resume can light the panel with no input to wake the lock, so after a
  // lock request the reader comes back once a sleep is seen; the blank
  // countdown then pauses it again if nothing else happens. The idle service
  // repeats the same request without sleeping, so the sleep has to be seen.
  function noteSleepRequested() {
    if (!lockRequested || !fingerprintPaused) return
    // logind holds a suspend for its inhibitor delay, at most 15 seconds here.
    fingerprintResumeTimer.ticksLeft = 20
    fingerprintResumeTimer.lastTickMs = Date.now()
    fingerprintResumeTimer.restart()
  }

  // User activity advances retries without recreating a busy retry loop.
  function nudgeFingerprint() {
    if (!lockRequested) return
    if (!fingerprintConfigured && fingerprintRecheckTimer.running) {
      var now = Date.now()
      if (FingerprintModel.shouldNudge(now, fingerprintLastNudgeMs, now - FingerprintModel.IDLE_CLEAR_MS, fingerprintRecheckTimer.interval)) {
        fingerprintLastNudgeMs = now
        fingerprintRecheckTimer.interval = FingerprintModel.MATCH_RETRY_MS
        fingerprintRecheckTimer.restart()
      }
      return
    }
    if (!fingerprintConfigured) return
    if (fingerprintPam.active || fingerprintAuthenticating) return
    if (!fingerprintRetryTimer.running) return
    var now = Date.now()
    if (!FingerprintModel.shouldNudge(now, fingerprintLastNudgeMs, fingerprintLastSettleMs, fingerprintRetryBackoffMs)) return
    fingerprintLastNudgeMs = now
    armFingerprintRetry(FingerprintModel.MATCH_RETRY_MS)
  }


  function armFingerprintRetry(delayMs) {
    fingerprintRetryTimer.interval = delayMs
    fingerprintRetryBackoffMs = delayMs
    fingerprintRetryDueMs = Date.now() + delayMs
    if (!fingerprintPaused) fingerprintRetryTimer.restart()
  }

  // Reset pre-sleep failures while the resume hook restarts fprintd.
  function noteFingerprintResumed() {
    var now = Date.now()
    if (FingerprintModel.inResumeGrace(now, fingerprintResumedAtMs)) return
    logEvent("fingerprint-resume: streak=" + fingerprintUnreachedStreak)
    fingerprintResumedAtMs = now
    fingerprintUnreachedStreak = 0
  }

  // A suspended PAM conversation may be orphaned by the daemon restart.
  function restartFingerprintAfterSleep() {
    noteFingerprintResumed()
    if (fingerprintAuthenticating || fingerprintPam.active) {
      if (fingerprintPam.active) fingerprintPam.abort()
      settleFingerprintAttempt()
      return
    }
    if (!fingerprintRetryTimer.running) return
    armFingerprintRetry(FingerprintModel.MATCH_RETRY_MS)
  }

  function runBlank() {
    if (root.pinChangeStep !== "" && !pinChangeProc.running) {
      logEvent("pin-change: dropped, the screen went dark")
      root.endPinChange()
      root.enteredPassword = ""
      root.failureMessage = ""
    }
    pauseFingerprint()
    if (!blankProcess.running) blankProcess.running = true
  }

  function submitPassword(value) {
    var password = String(value || "")
    if (!lockRequested || authenticatingPassword || password.length === 0) return
    if (pinChangeStep === "new" || pinChangeStep === "repeat") {
      submitNewPin(password)
      return
    }

    runWake()
    pendingPassword = password
    failureMessage = ""
    authenticatingPassword = true
    passwordAttemptOpen = true

    if (!passwordPam.start()) {
      handlePasswordFailure()
      return
    }

    Qt.callLater(respondToPasswordPrompt)
  }

  function respondToPasswordPrompt() {
    if (!authenticatingPassword || !passwordPam.active || !passwordPam.responseRequired) return
    passwordPam.respond(pendingPassword)
  }

  function handlePasswordFailure() {
    if (!lockRequested || !passwordAttemptOpen) return
    passwordAttemptOpen = false

    authenticatingPassword = false
    enteredPassword = ""
    pendingPassword = ""
    failedAttempts += 1
    failureMessage = I18n.t("lock.authenticationFailed").arg(I18n.formatNumber(failedAttempts))
    runWake()
  }

  function startFingerprint() {
    // Turning the PIN off takes the PIN itself.
    if (!lockRequested || !sessionLock.secure || !fingerprintConfigured || fingerprintPaused || pinOffPending) return
    // So does changing it.
    if (pinChangeStep !== "") return
    if (fingerprintPam.active || fingerprintAuthenticating) return

    fingerprintAuthenticating = true
    fingerprintAttemptReachedDevice = false
    fingerprintAttemptFastError = false
    fingerprintAttemptPromptedAtMs = 0
    if (!fingerprintPam.start()) {
      // Pace a failed start while checking whether its PAM configuration was
      // removed; a definitive "no" stops retries and hides the indicator.
      settleFingerprintAttempt()
      refreshFingerprintStatus()
      return
    }
    // Bound claims that never prompt; a normal verify waits for a finger
    // under pam_fprintd's own timeout after reaching the reader.
    fingerprintReachTimer.restart()
  }

  // A prompt proves the claim landed, so stop waiting for reachability.
  function noteFingerprintReachedDevice() {
    if (fingerprintAttemptReachedDevice) return
    fingerprintAttemptReachedDevice = true
    fingerprintAttemptPromptedAtMs = Date.now()
    fingerprintReachTimer.stop()
  }

  // abort() gives no completion signal; settle the attempt here.
  function timeoutFingerprintReach() {
    logEvent("fingerprint-reach-timeout")
    if (fingerprintPam.active) fingerprintPam.abort()
    settleFingerprintAttempt()
  }

  // onError and onCompleted can both fire; settle each attempt once.
  function settleFingerprintAttempt(deviceError) {
    if (!fingerprintAuthenticating) return
    fingerprintAuthenticating = false
    fingerprintReachTimer.stop()
    if (!lockRequested || !fingerprintConfigured) return

    // An error can arrive before the sleep watcher notices the wall-clock gap.
    var now = Date.now()
    fingerprintAttemptFastError = !!deviceError && fingerprintAttemptReachedDevice && now - fingerprintAttemptPromptedAtMs < FingerprintModel.FAST_ERROR_MS
    var usableAttempt = fingerprintAttemptReachedDevice && !fingerprintAttemptFastError
    if (!usableAttempt && fingerprintSleepWatch.running
        && FingerprintModel.spannedSleep(now - fingerprintSleepWatch.lastTickMs, fingerprintSleepWatch.interval)) {
      noteFingerprintResumed()
    }

    // Reached attempts are the steady state (one per swipe window), so only
    // the misses and the recovery from them leave a trace.
    var previousStreak = fingerprintUnreachedStreak
    var inGrace = FingerprintModel.inResumeGrace(now, fingerprintResumedAtMs)
    fingerprintUnreachedStreak = FingerprintModel.nextStreak(previousStreak, usableAttempt, inGrace)
    if (!usableAttempt) {
      var crossed = !FingerprintModel.isUnavailable(previousStreak) && FingerprintModel.isUnavailable(fingerprintUnreachedStreak)
      logEvent((crossed ? "fingerprint-unavailable" : "fingerprint-unreached") + ": streak=" + fingerprintUnreachedStreak)
    } else if (previousStreak > 0) {
      logEvent("fingerprint-recovered: streak=" + previousStreak)
    }
    fingerprintLastSettleMs = now
    armFingerprintRetry(FingerprintModel.retryDelayMs(fingerprintUnreachedStreak))
  }

  function handleFingerprintFinished(result) {
    if (result === PamResult.Success && lockRequested) {
      // A match after a run of misses is the recovery too; the unlock resets
      // the streak without settling, so log it here or it leaves no trace.
      if (fingerprintUnreachedStreak > 0) logEvent("fingerprint-recovered: streak=" + fingerprintUnreachedStreak)
      finishUnlock()
    } else {
      settleFingerprintAttempt(result === PamResult.Error)
    }
  }

  WlSessionLock {
    id: sessionLock

    locked: false

    onSecureStateChanged: {
      root.logEvent("secure=" + secure)
      if (secure) {
        // The compositor hides the session now: the desktop's windows map
        // behind the lock (Startup.desktopHeld).
        Startup.desktopHeld = false
        root.pendingSessionLock = false
        pendingSessionLockTimer.stop()
        root.startFingerprint()
      }
    }

    onLockStateChanged: {
      root.logEvent("session-locked=" + locked)

      if (locked) {
        root.pendingSessionLock = false
        pendingSessionLockTimer.stop()
      }

      if (!locked) root.pinOffPending = false
      if (!locked) root.endPinChange()
      if (!locked && root.lockRequested) {
        root.lockRequested = false
        root.pendingSessionLock = false
        pendingSessionLockTimer.stop()
        root.resetAuthenticationState()
        root.runWake()
      }
    }

    WlSessionLockSurface {
      id: lockSurface
      color: Commons.Color.background

      LockView {
        id: lockView
        // Right-to-left languages read this window mirrored.
        LayoutMirroring.enabled: Commons.I18n.rightToLeft
        LayoutMirroring.childrenInherit: true
        anchors.fill: parent
        panelScreen: lockSurface.screen
        backgroundPath: root.backgroundPath
        videoPosterPath: root.videoPosterPath
        backgroundVersion: Wallpaper.revision
        nativeWallpaperSize: root.lockWallpaperSize
        fingerprintConfigured: root.fingerprintConfigured || root.fingerprintUnavailable
        fingerprintUnavailable: root.fingerprintUnavailable
        authenticatingPassword: root.authenticatingPassword
        failureMessage: root.failureMessage
        failedAttempts: root.failedAttempts
        pinChangeStep: root.pinChangeStep
        inputEnabled: root.lockRequested
        loadBackground: root.locked
        passwordText: root.enteredPassword
        stayAwake: root.stayAwake
        focusMode: root.focusMode
        onPasswordTextEdited: function(password) { root.enteredPassword = password }
        onSubmitPassword: function(password) { root.submitPassword(password) }
        onClearFailureRequested: root.failureMessage = ""
        onCancelPinChange: root.cancelPinChange()
        onWakeRequested: root.runInputWake()
      }

      // At session start: the lock is secure and its wallpaper drawn; a few
      // frames on, the startup cover lifts onto it.
      property int shownFrames: 0
      FrameAnimation {
        running: root.startLocked && !root.startupLifted && sessionLock.secure && lockView.backgroundDrawn
        onTriggered: {
          lockSurface.shownFrames += 1
          if (lockSurface.shownFrames >= 3) root.liftStartup()
        }
      }
    }
  }

  OnDemandLoader { id: windowLoader; requested: root.previewVisible; sourceComponent: windowComponent }
  property Component windowComponent: PanelWindow {
    id: previewWindow
    // Right-to-left languages read this window mirrored.
    Binding { target: previewWindow.contentItem; property: "LayoutMirroring.enabled"; value: Commons.I18n.rightToLeft }
    Binding { target: previewWindow.contentItem; property: "LayoutMirroring.childrenInherit"; value: true }

    visible: root.previewVisible
    anchors { top: true; bottom: true; left: true; right: true }
    color: "transparent"
    WlrLayershell.namespace: "omarchy-lock-preview"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive
    exclusionMode: ExclusionMode.Ignore

    LockView {
      anchors.fill: parent
      panelScreen: previewWindow.screen
      backgroundPath: root.backgroundPath
      videoPosterPath: root.videoPosterPath
      backgroundVersion: Wallpaper.revision
      nativeWallpaperSize: root.lockWallpaperSize
      fingerprintConfigured: root.fingerprintConfigured || root.fingerprintUnavailable
      fingerprintUnavailable: root.fingerprintUnavailable
      authenticatingPassword: false
      failureMessage: ""
      failedAttempts: 0
      inputEnabled: false
      loadBackground: root.previewVisible
      passwordText: ""
      stayAwake: root.stayAwake
      focusMode: root.focusMode
    }

    MouseArea {
      anchors.fill: parent
      acceptedButtons: Qt.LeftButton | Qt.RightButton
      onClicked: root.previewVisible = false
    }
  }

  PamContext {
    id: passwordPam
    config: "omarchy-lock-password"
    user: root.userName

    onResponseRequiredChanged: root.respondToPasswordPrompt()
    onPamMessage: root.respondToPasswordPrompt()

    onCompleted: function(result) {
      var attempted = root.pendingPassword
      root.authenticatingPassword = false
      root.pendingPassword = ""

      if (!root.lockRequested) return
      if (result === PamResult.Success) {
        root.passwordAttemptOpen = false
        if (root.pinChangeStep === "current") {
          // The current PIN is right: the lock stays for the new one.
          root.pinChangeCurrent = attempted
          root.pinChangeStep = "new"
          root.failedAttempts = 0
          root.enteredPassword = ""
          return
        }
        if (root.pinOffPending) root.applyPinOff()
        root.finishUnlock()
      } else root.handlePasswordFailure()
    }

    onError: function(error) {
      root.handlePasswordFailure()
    }
  }

  // Change PIN's root half; the PINs go on its stdin, never on its command line.
  Process {
    id: pinChangeProc
    property string secret: ""
    command: ["pkexec", "/usr/lib/omarchy-a/pin-change"]
    stdinEnabled: true
    onStarted: { write(secret); secret = "" }
    onExited: function(exitCode) { root.finishPinChange(exitCode) }
  }
  // A helper that never started (no pkexec) has no exit to report: the keys
  // would stay busy. It counts as not changed.
  Timer {
    interval: 2000
    repeat: true
    running: root.authenticatingPassword && root.pinChangeStep === "repeat"
    onTriggered: if (!pinChangeProc.running) root.finishPinChange(1)
  }

  PamContext {
    id: fingerprintPam
    config: "omarchy-lock-fingerprint"
    user: root.userName

    onPamMessage: {
      if (!messageIsError) root.noteFingerprintReachedDevice()
    }

    onCompleted: function(result) {
      root.handleFingerprintFinished(result)
    }

    onError: function(error) {
      root.settleFingerprintAttempt(true)
    }
  }

  readonly property string lockWallpaperPath: videoBackground ? videoPosterPath : backgroundPath
  readonly property var backgroundService: shell ? shell.firstPartyServiceFor("omarchy.background") : null
  readonly property var lockWallpaperSize: backgroundService && backgroundService.nativeSizes
    ? backgroundService.nativeSizes[lockWallpaperPath] : null
  // Looks the screen-sized copy up before the lock asks for it, so its first frame has the wallpaper.
  readonly property string lockWallpaperFile: Wallpaper.display(lockWallpaperPath)

  Timer {
    id: fingerprintRetryTimer
    interval: FingerprintModel.MATCH_RETRY_MS
    repeat: false
    onTriggered: root.startFingerprint()
  }

  // Detect resume both during an active attempt and during backoff.
  Timer {
    id: fingerprintSleepWatch
    interval: 1000
    repeat: true
    running: root.lockRequested && root.fingerprintConfigured && (!root.fingerprintPaused || root.fingerprintAuthenticating)
    property double lastTickMs: 0
    onRunningChanged: lastTickMs = Date.now()
    onTriggered: {
      var now = Date.now()
      var slept = FingerprintModel.spannedSleep(now - lastTickMs, interval)
      lastTickMs = now
      if (slept) root.restartFingerprintAfterSleep()
    }
  }

  // Timers stand still through a suspend, so the first tick after a resume
  // sees the wall clock jump. Runs only for the seconds after a lock request
  // that a suspend can take to begin.
  Timer {
    id: fingerprintResumeTimer
    interval: 1000
    repeat: true
    property int ticksLeft: 0
    property double lastTickMs: 0
    onTriggered: {
      var now = Date.now()
      var slept = FingerprintModel.spannedSleep(now - lastTickMs, interval)
      lastTickMs = now
      if (slept && root.lockRequested && root.fingerprintPaused) {
        stop()
        root.fingerprintSleptWhilePaused = true
        root.resumeFingerprint()
        root.armBlankTimer(idleBlankTimer.resumeMs)
      } else if (slept || !root.fingerprintPaused || --ticksLeft <= 0) {
        stop()
      }
    }
  }

  Timer {
    id: fingerprintReachTimer
    interval: FingerprintModel.REACH_TIMEOUT_MS
    repeat: false
    onTriggered: root.timeoutFingerprintReach()
  }

  Process {
    id: readlinkProc
    property bool pending: false
    onExited: if (pending) { pending = false; Qt.callLater(root.refreshBackground) }
    command: ["bash", "-c", "path=$(readlink -f -- \"$1\") && printf '%s\\n%s\\n' \"$path\" \"$(stat -Lc %Y:%s -- \"$path\" 2>/dev/null)\"", "_", root.currentBackgroundLink]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var lines = String(text || "").split("\n")
        var next = String(lines[0] || "").trim()
        var signature = String(lines[1] || "").trim()
        if (next !== root.backgroundPath) {
          root.videoPosterPath = ""
          root.backgroundPath = next
          root.backgroundSignature = signature
          Wallpaper.revision++
        } else if (signature !== root.backgroundSignature) {
          root.backgroundSignature = signature
          Wallpaper.revision++
        }
        root.refreshPoster()
      }
    }
  }

  Process {
    id: posterProc
    property string sourcePath: ""
    command: ["bash", Quickshell.env("OMARCHY_PATH") + "/shell/plugins/lock/poster.sh", sourcePath]
    stdout: StdioCollector { id: posterOutput; waitForEnd: true }
    onExited: function(exitCode) {
      if (sourcePath !== root.backgroundPath) {
        root.refreshPoster()
      } else {
        root.videoPosterPath = exitCode === 0 ? String(posterOutput.text || "").trim() : ""
      }
    }
  }

  // Keep fprintd errors distinguishable from an explicit empty enrollment.
  Process {
    id: fingerprintCheckProc
    command: ["bash", "-c", "if [[ -f /etc/pam.d/omarchy-lock-fingerprint ]] && command -v fprintd-list >/dev/null 2>&1; then LC_ALL=C fprintd-list \"$USER\" 2>&1; else echo no; fi"]
    stdout: StdioCollector { id: fingerprintCheckStdout; waitForEnd: true }
    onExited: root.applyFingerprintProbe(fingerprintCheckStdout.text)
  }

  // Retries a probe that could not reach fprintd, paced like the attempt
  // retries so a daemon that stays unreachable is asked about ever less often.
  Timer {
    id: fingerprintRecheckTimer
    interval: FingerprintModel.ERROR_RETRY_BASE_MS
    repeat: false
    onTriggered: root.refreshFingerprintStatus()
  }

  Process {
    id: strandedLockCheckProc
    // $PPID is this shell: a crash re-execs in place, so its pid is the one to skip.
    command: ["bash", "-c", "omarchy-hyprland-session-lock-stranded \"$PPID\""]
    onExited: function(exitCode) {
      // No output to read the lock off yet.
      if (exitCode === 2) return

      root.strandedLockResolved = true

      // A lock taken while this was in flight is this shell's own.
      root.strandedLock = exitCode === 0 && !root.currentlyLocked()
      root.recoverStrandedLock()
    }
  }

  Process {
    id: inputWakeCheck
    command: ["/usr/libexec/omarchy-powerctl", "input"]
    onExited: function(exitCode) { if (exitCode === 0) root.runWake() }
  }

  Process {
    id: unlockedProcess
    // omarchy-powerd: USB devices plugged in from now on are enabled again.
    command: ["/usr/libexec/omarchy-powerctl", "unlocked"]
  }

  Process {
    id: wakeProcess
    command: Quickshell.env("OMARCHY_TOUCH_MODE") === "1" ? ["/usr/libexec/omarchy-powerctl", "wake"] : ["omarchy-system-wake"]
  }

  Process {
    id: blankProcess
    command: Quickshell.env("OMARCHY_TOUCH_MODE") === "1" ? ["/usr/libexec/omarchy-powerctl", "idle"] : ["bash", "-c", "omarchy-brightness-keyboard off; omarchy-brightness-display off"]
  }

  Timer {
    id: idleBlankTimer
    // Orchard: a tablet lock stays lit for 30 s before the panel darkens.
    readonly property int idleMs: Quickshell.env("OMARCHY_TOUCH_MODE") === "1" ? 30000 : 5000
    // A resume reaches this as soon as the kernel thaws, seconds before the
    // panel lights (on NVIDIA it waits out a VT switch and a modeset), so the
    // idle run-up blanked the lock just as it appeared.
    readonly property int resumeMs: Math.max(idleMs, 15000)
    interval: idleMs
    repeat: false
    property double armedAt: 0
    onTriggered: {
      // A countdown frozen by suspend fires right after resume, which would
      // blank the freshly woken unlock screen under the user. Wall-clock time
      // exposes the gap: take a fresh run-up instead of blanking.
      if (Date.now() - armedAt > interval + 2000) {
        root.armBlankTimer(resumeMs)
        return
      }
      // Only a password check in flight should hold the display up. The
      // fingerprint PAM stays armed for the whole lock, so gating on
      // `authenticating` here would keep the panel lit until unlock.
      if (root.lockRequested && sessionLock.secure && !root.authenticatingPassword) root.runBlank()
    }
  }

  // omarchy-powerd's own idle timer would darken the first lock after the
  // desktop's idle timeout; it is held off while the first lock lasts, which
  // then blanks after its ten minutes (idleBlankTimer).
  Timer {
    interval: 60000
    repeat: true
    triggeredOnStart: true
    running: root.firstLock && root.lockRequested
    onTriggered: if (!firstLockHold.running) firstLockHold.running = true
  }
  Process {
    id: firstLockHold
    command: ["/usr/libexec/omarchy-powerctl", "active"]
  }

  Timer {
    id: pendingSessionLockTimer
    // Waiting for a screen: soon. After a refused lock: once a second, as
    // Quickshell logs a warning for each refusal.
    readonly property int screenMs: 100
    readonly property int refusedMs: 1000
    interval: screenMs
    repeat: true
    onTriggered: root.requestSessionLock()
  }

  Timer {
    id: strandedLockRetryTimer
    interval: 500
    repeat: true
    // Covers the compositor settling; screens coming back re-arm it.
    readonly property int budget: 20
    property int remaining: 20
    running: !root.strandedLockResolved && remaining > 0

    function rearm() {
      if (!root.strandedLockResolved) remaining = budget
    }

    onTriggered: {
      remaining -= 1
      root.checkStrandedLock()
    }
  }

  Connections {
    target: Quickshell
    function onScreensChanged() {
      var screens = root.realScreenCount()
      if (screens > root.knownScreenCount) {
        root.resumeFingerprint()
        if (root.lockRequested) root.armBlankTimer()
      }
      root.knownScreenCount = screens
      root.requestSessionLock()

      // A monitor still coming up has no workspace, so cannot answer yet.
      strandedLockRetryTimer.rearm()
      root.checkStrandedLock()
    }
  }

  onAuthenticatingPasswordChanged: {
    if (!lockRequested) return
    if (authenticatingPassword) idleBlankTimer.stop()
    else armBlankTimer()
  }

  // Only the session's start lock can be the first; the mark ends it for good.
  FileView {
    path: root.startLocked ? root.firstLockMark : ""
    printErrors: false
    onLoaded: root.firstLock = false
    onLoadFailed: root.firstLock = root.startLocked
  }

  Process {
    id: firstLockDone
    command: ["sh", "-c", "mkdir -p \"${1%/*}\" && : > \"$1\"", "sh", root.firstLockMark]
  }

  FileView {
    path: "/etc/pam.d/omarchy-lock-password"
    watchChanges: true
    printErrors: false
    onLoaded: root.passwordPamConfigured = true
    onLoadFailed: root.passwordPamConfigured = false
    onFileChanged: reload()
  }

  // No lock before PAM is known good. An answer from before then may be stale --
  // the failsafe can be cleared from a TTY -- so re-ask rather than act on it.
  onPasswordPamConfiguredChanged: {
    if (!passwordPamConfigured) return
    takeStartLock()

    strandedLock = false
    strandedLockResolved = false
    strandedLockRetryTimer.rearm()
    checkStrandedLock()
  }

  // The start lock is the session's, taken once by each shell process: a
  // reload (an update while the tablet is in use) builds this service anew
  // and must not lock the screen again. A shell started anew (a crash, a
  // restart) does take it.
  FileView {
    id: startLockMark
    path: root.runtimeDir + "/omarchy-start-lock-pid"
    printErrors: false
    blockLoading: true
  }

  function takeStartLock() {
    if (!startLocked || startLockTaken || !root.userConfigKnown) return
    if (!root.requirePin) {
      // Decided once: turning the PIN on later does not lock a running
      // session (the next lock request does).
      startLockTaken = true
      logEvent("start-unlocked: no PIN required")
      Startup.desktopHeld = false
      liftStartup()
      return
    }
    if (!passwordPamConfigured) return
    var taken = ""
    try { taken = String(startLockMark.text() || "").trim() } catch (e) { taken = "" }
    if (taken === String(Quickshell.processId)) {
      // A reload: this process took the start lock before, and was
      // unlocked since (reloads wait for the unlock).
      startLockTaken = true
      Startup.desktopHeld = false
      return
    }
    startLockTaken = beginLock()
    if (startLockTaken) {
      startLockMark.setText(Quickshell.processId + "\n")
      logEvent("start-locked")
    }
  }

  // The lock is on screen: lift Labwc's startup cover, and record for the
  // installer that the PIN screen is on (omarchy-desktop-ready pin-screen).
  Binding {
    target: Startup
    property: "drawingLock"
    value: root.startLocked && root.lockRequested && !root.startupLifted
  }
  Binding {
    target: SessionStatus
    property: "screenLocked"
    value: root.locked
  }

  function liftStartup() {
    if (startupLifted) return
    startupLifted = true
    var file = Quickshell.env("LABWC_STARTUP_READY") || ""
    if (file !== "") Quickshell.execDetached(["touch", file])
    pinScreenReadiness.running = true
    logEvent("start-lock-shown")
  }

  // A child of the shell, so the record names the shell's process.
  Process {
    id: pinScreenReadiness
    command: ["/usr/libexec/omarchy-desktop-ready", "pin-screen"]
  }

  Component.onCompleted: {
    knownScreenCount = realScreenCount()
    refreshBackground()
    refreshFingerprintStatus()
    checkStrandedLock()
    takeStartLock()
  }

  ShellIpc {
    target: "lock"

    function lock(): string {
      // No PIN required: nothing to lock. A lock already held (taken before
      // the setting changed) is kept until it is unlocked as usual.
      if (!root.requirePin && !root.currentlyLocked()) {
        root.logEvent("lock-skipped: no PIN required")
        return "ok"
      }
      if (!root.passwordPamConfigured) return "missing-pam"
      // A lock (Power, the Smart Cover, a sleep) during Change PIN is a lock
      // like any other: the change ends.
      if (root.pinChangeStep !== "" && !pinChangeProc.running) {
        root.logEvent("pin-change: dropped, the tablet was locked")
        root.endPinChange()
        root.enteredPassword = ""
        root.failureMessage = ""
      }
      // omarchy-system-sleep-lock asks for the lock before every suspend.
      if (root.currentlyLocked()) root.noteSleepRequested()
      if (!root.currentlyLocked() && !root.beginLock()) return "failed"
      // An earlier request still without its session lock is tried again
      // now; the caller waits for "secure" in status.
      root.retrySessionLock()
      return "ok"
    }

    function woke(): string {
      if (root.currentlyLocked()) {
        root.armBlankTimer()
        root.resumeFingerprint()
      }
      return "ok"
    }

    function isLocked(): string {
      return root.currentlyLocked() ? "true" : "false"
    }

    function status(): string {
      // "locked" counts a request too (Home and the idle screensaver hold off
      // for it); only "secure" says the desktop cannot be seen.
      return JSON.stringify({
        locked: root.currentlyLocked(),
        state: root.lockState(),
        refusals: root.sessionLockRefusals,
        requested: root.lockRequested,
        pending: root.pendingSessionLock,
        sessionLocked: sessionLock.locked,
        // Without a PIN, unlocked is as secure as the user asked for.
        secure: sessionLock.secure || (!root.requirePin && !root.currentlyLocked()),
        requirePin: root.requirePin,
        pinOffPending: root.pinOffPending,
        pinChange: root.pinChangeStep,
        realScreens: root.realScreenCount(),
        passwordPam: root.passwordPamConfigured,
        fingerprint: root.fingerprintConfigured,
        fingerprintUnavailable: root.fingerprintUnavailable,
        authenticating: root.authenticating,
        lastEvent: root.lastEvent,
        lastEventAt: root.lastEventAt
      })
    }

    function preview(): string {
      root.refreshFingerprintStatus()
      root.previewVisible = true
      return "ok"
    }

    function hidePreview(): string {
      root.previewVisible = false
      return "ok"
    }
  }
}

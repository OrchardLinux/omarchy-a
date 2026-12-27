import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import "IdleModel.js" as IdleModel
import qs.Commons

Item {
  id: root

  // Injected by omarchy-shell (the first-party service loader).
  property var shell: null

  readonly property string home: Quickshell.env("HOME")
  readonly property string stayAwakeStateDir: home + "/.local/state/omarchy/indicators"
  readonly property string stayAwakeStatePath: stayAwakeStateDir + "/stay-awake"
  readonly property int defaultScreensaverSeconds: 150
  readonly property int defaultLockSeconds: 300
  // idle.blank: the screen goes off this long without input, before the lock
  // and without it (0: with the lock, as before).
  readonly property int defaultScreenOffSeconds: 0
  readonly property int defaultIdleRefreshSeconds: 5
  readonly property var idleConfig: shell && shell.shellConfig && shell.shellConfig.idle
    ? shell.shellConfig.idle : (shell && shell.idleConfig ? shell.idleConfig : ({}))
  readonly property int screensaverTimeoutSeconds: secondsFromConfig(idleConfig.screensaver, defaultScreensaverSeconds)
  readonly property int lockTimeoutSeconds: secondsFromConfig(idleConfig.lock, defaultLockSeconds)
  readonly property int screenOffTimeoutSeconds: secondsFromConfig(idleConfig.blank, defaultScreenOffSeconds)
  readonly property int idleRefreshTimeoutSeconds: secondsFromConfig(idleConfig.refreshRate, defaultIdleRefreshSeconds)
  readonly property bool screensaverEnabled: screensaverTimeoutSeconds > 0
  readonly property bool lockEnabled: lockTimeoutSeconds > 0
  // The idle lock (and the dim before it) is omarchy-powerd's own timer, so a
  // busy or hung shell cannot keep the tablet unlocked. This service only
  // tells it the user's timeout (0: never, Stay Awake) and holds it off while
  // an idle inhibitor (a video) lasts: see powerdIdleSeconds below.
  readonly property bool idleTimersEnabled: screensaverEnabled
  readonly property int firstIdleTimeoutSeconds: IdleModel.firstIdleTimeout(screensaverTimeoutSeconds, 0)
  readonly property int screensaverDelaySeconds: IdleModel.delayAfterFirstIdle(screensaverTimeoutSeconds, firstIdleTimeoutSeconds)
  readonly property var batteryService: shell ? shell.firstPartyServiceFor("omarchy.battery") : null
  readonly property bool mediaRefreshAllowed: batteryService !== null && batteryService.activeProfileMediaRefresh30Hz === true
  readonly property bool idleEnabled: stayAwakeStateLoaded && !stayAwake
  readonly property bool idleRefreshEnabled: idleEnabled && idleRefreshSupported && idleRefreshTimeoutSeconds > 0
  readonly property bool mediaRefreshEnabled: stayAwakeStateLoaded && idleRefreshSupported && idleRefreshTimeoutSeconds > 0 && mediaRefreshAllowed

  // A retimed IdleMonitor can reuse its notification's address and never rebind isIdle; pulsing it off sends the pointer through null.
  // While idle that pulse would read as the user coming back, so retiming waits until they have.
  function retimeIdleMonitor() {
    var timeout = Math.max(1, root.firstIdleTimeoutSeconds)
    if (idleMonitor.isIdle || idleMonitor.timeout === timeout) return

    idleMonitor.timeout = timeout
    if (root.idleEnabled) {
      root.logEvent("idle-monitor-rearm", "timeout=" + timeout)
      idleMonitorRearmTimer.restart()
    }
  }

  function retimeRefreshIdleMonitor() {
    var timeout = Math.max(1, root.idleRefreshTimeoutSeconds)
    if (!refreshIdleMonitor.isIdle && refreshIdleMonitor.timeout !== timeout) {
      refreshIdleMonitor.timeout = timeout
      if (root.idleRefreshEnabled) {
        root.logEvent("refresh-monitor-rearm", "timeout=" + timeout)
        refreshIdleMonitorRearmTimer.restart()
      }
    }
    var mediaTimeout = timeout + 1
    if (!mediaRefreshIdleMonitor.isIdle && mediaRefreshIdleMonitor.timeout !== mediaTimeout) {
      mediaRefreshIdleMonitor.timeout = mediaTimeout
      if (root.mediaRefreshEnabled) {
        root.logEvent("media-refresh-monitor-rearm", "timeout=" + mediaTimeout)
        mediaRefreshIdleMonitorRearmTimer.restart()
      }
    }
  }

  onFirstIdleTimeoutSecondsChanged: retimeIdleMonitor()
  onIdleRefreshTimeoutSecondsChanged: retimeRefreshIdleMonitor()

  property bool stayAwake: false
  property bool stayAwakeStateLoaded: false
  property bool hasPendingStayAwakePersist: false
  property bool pendingStayAwakePersist: false
  property bool idledThisCycle: false
  property bool screensaverStartedThisCycle: false
  property bool idleRefreshSupported: false
  property bool mediaRefreshSupported: false
  property bool refreshProbeConfirmed: false
  property bool refreshLowered: false
  property string refreshLoweredTier: ""
  property string refreshFailedTier: ""
  property bool refreshLowerFailedThisIdle: false
  property bool refreshManualOverrideThisIdle: false
  property string refreshOutput: ""
  property string refreshSavedMode: ""
  property real refreshSavedRefresh: 0
  property string refreshIdleMode: ""
  property string refreshApplyingTarget: ""
  property string refreshApplyingTier: ""
  property string refreshApplyingMode: ""
  property string refreshProbePurpose: ""
  property bool refreshProbeExited: false
  property bool refreshProbeStreamDone: false
  property int refreshProbeExitCode: -1
  property string refreshProbeText: ""
  property int refreshProbeRetries: 0
  property int refreshRestoreRetries: 0
  property string lastEvent: "starting"
  property string lastEventAt: ""

  function secondsFromConfig(value, fallback) {
    return IdleModel.secondsFromConfig(value, fallback)
  }

  function nowIso() {
    return new Date().toISOString()
  }

  function logEvent(event, details) {
    var suffix = details === undefined || details === null || details === "" ? "" : ": " + String(details)
    root.lastEventAt = nowIso()
    root.lastEvent = event + suffix
    console.log("omarchy idle " + root.lastEventAt + " " + root.lastEvent)
  }

  function runProcess(process, label, command) {
    if (process.running) {
      logEvent("process-skip", label + " already running")
      return false
    }
    logEvent("process-start", label + " " + command)
    process.command = ["bash", "-lc", command]
    process.running = true
    return true
  }

  function launchScreensaver() {
    root.screensaverStartedThisCycle = true
    screensaverLaunchGraceTimer.restart()
    runProcess(screensaverProcess, "screensaver", "[[ $(omarchy-shell lock isLocked 2>/dev/null) == \"true\" ]] || omarchy-launch-screensaver")
  }

  function startIdleCycle() {
    if (root.idledThisCycle) {
      logEvent("idle-cycle-already-running")
      return
    }

    logEvent("idle-cycle-start", "screensaver=" + root.screensaverTimeoutSeconds)
    root.idledThisCycle = true
    root.screensaverStartedThisCycle = false

    // Set this cycle's deadlines once: a bound interval would restart a pending
    // timer from the moment shell.json changes, launching early or late.
    if (root.screensaverEnabled) {
      if (root.screensaverDelaySeconds === 0) launchScreensaver()
      else {
        screensaverTimer.interval = root.screensaverDelaySeconds * 1000
        screensaverTimer.restart()
      }
    }
  }

  function cancelIdleCycle(reason) {
    logEvent("idle-cycle-cancel", reason || "requested")
    screensaverTimer.stop()
    screensaverLaunchGraceTimer.stop()

    if (root.idledThisCycle) runProcess(wakeProcess, "wake", "omarchy-system-wake")

    root.idledThisCycle = false
    root.screensaverStartedThisCycle = false
  }

  function handleActiveSignal() {
    // omarchy-powerd reads the input devices itself: a touch in its idle grace
    // wakes the panel without the shell.
    if (!root.idledThisCycle) return

    // Starting the screensaver can make the compositor report activity, so the
    // launch grace ignores it.
    if (root.screensaverStartedThisCycle && screensaverLaunchGraceTimer.running) {
      logEvent("idle-monitor-active", "screensaver cycle remains armed")
      return
    }

    userReturned()
  }

  function userReturned() {
    // Input the screensaver never sees (a bound media key, a touchscreen) still means the user is back.
    if (root.screensaverStartedThisCycle) screensaverStopProcess.running = true
    cancelIdleCycle("activity")
  }

  function handleScreensaverExited() {
    // Closing while the user is active is a dismissal, even inside the launch grace.
    if (root.idleEnabled && root.idledThisCycle && root.screensaverStartedThisCycle && !idleMonitor.isIdle) {
      cancelIdleCycle("screensaver-dismissed")
    }
  }

  function handleIdleChanged() {
    logEvent("idle-monitor", idleMonitor.isIdle ? "idle" : "active")
    if (!root.idleEnabled || !root.idleTimersEnabled) return

    if (idleMonitor.isIdle) startIdleCycle()
    else handleActiveSignal()
  }

  function startRefreshProbe(purpose) {
    if (refreshProbeProcess.running) return false
    root.refreshProbePurpose = purpose
    root.refreshProbeExited = false
    root.refreshProbeStreamDone = false
    root.refreshProbeExitCode = -1
    root.refreshProbeText = ""
    refreshProbeProcess.running = true
    return true
  }

  function maybeFinishRefreshProbe() {
    if (!root.refreshProbeExited || !root.refreshProbeStreamDone) return
    var code = root.refreshProbeExitCode
    var raw = root.refreshProbeText
    root.refreshProbeExited = false
    root.refreshProbeStreamDone = false
    root.handleRefreshProbeExited(code, raw)
  }

  function scheduleRefreshProbeRetry() {
    if (root.refreshProbeRetries >= 3) return
    root.refreshProbeRetries++
    refreshProbeRetryTimer.restart()
  }

  function scheduleRefreshRestoreRetry() {
    if (root.refreshRestoreRetries >= 3) return
    root.refreshRestoreRetries++
    refreshRestoreRetryTimer.restart()
  }

  function desiredRefreshTier() {
    if (root.idleRefreshEnabled && refreshIdleMonitor.isIdle) return "idle"
    if (root.mediaRefreshEnabled && mediaRefreshIdleMonitor.isIdle) return "media"
    return "active"
  }

  function clearRefreshLoweredState() {
    root.refreshLowered = false
    root.refreshLoweredTier = ""
    root.refreshSavedMode = ""
    root.refreshSavedRefresh = 0
    root.refreshIdleMode = ""
    root.refreshRestoreRetries = 0
    refreshRestoreRetryTimer.stop()
  }

  function reconcileRefreshRate() {
    if (refreshProbeProcess.running || refreshApplyProcess.running) return

    var desired = desiredRefreshTier()
    if (desired !== "active") {
      if (root.refreshManualOverrideThisIdle) return
      if (!root.refreshLowered) {
        if (!root.refreshLowerFailedThisIdle || root.refreshFailedTier !== desired) {
          refreshRestoreRetryTimer.stop()
          startRefreshProbe("lower:" + desired)
        }
      } else if (root.refreshLoweredTier !== desired) {
        if (!root.refreshLowerFailedThisIdle || root.refreshFailedTier !== desired) {
          refreshRestoreRetryTimer.stop()
          startRefreshProbe("switch:" + desired)
        }
      }
    } else if (root.refreshLowered) {
      if (!root.refreshOutput || !root.refreshSavedMode || !root.refreshIdleMode) {
        clearRefreshLoweredState()
        return
      }
      startRefreshProbe("verify-restore")
    }
  }

  function handleRefreshProbeExited(exitCode, raw) {
    var purpose = root.refreshProbePurpose
    root.refreshProbePurpose = ""

    if (purpose === "detect") {
      if (exitCode !== 0) {
        scheduleRefreshProbeRetry()
        return
      }
      var detected = IdleModel.selectIdleRefreshPlan(raw)
      if (!detected.valid || !detected.hasEnabledInternal) {
        // Output list is empty or panel not enabled yet: do not permanently disable.
        scheduleRefreshProbeRetry()
        return
      }
      root.refreshProbeRetries = 0
      root.refreshProbeConfirmed = true
      root.idleRefreshSupported = detected.supported
      root.mediaRefreshSupported = !!detected.mediaSupported
      Qt.callLater(root.reconcileRefreshRate)
      return
    }

    if (purpose.indexOf("lower:") === 0) {
      var targetTier = purpose.slice(6)
      if (desiredRefreshTier() !== targetTier || root.refreshLowered) {
        Qt.callLater(root.reconcileRefreshRate)
        return
      }
      if (exitCode !== 0) {
        root.refreshLowerFailedThisIdle = true
        root.refreshFailedTier = targetTier
        return
      }
      var plan = IdleModel.selectIdleRefreshPlan(raw)
      if (!plan.valid || !plan.hasEnabledInternal) {
        root.refreshLowerFailedThisIdle = true
        root.refreshFailedTier = targetTier
        return
      }
      root.idleRefreshSupported = plan.supported
      root.mediaRefreshSupported = !!plan.mediaSupported
      var targetMode = targetTier === "media" ? plan.mediaMode : plan.idleMode
      if (!targetMode || !plan.output) return

      root.refreshOutput = plan.output
      root.refreshSavedMode = plan.activeMode
      root.refreshSavedRefresh = plan.activeRefresh
      root.refreshIdleMode = targetMode
      root.refreshApplyingTarget = "lower"
      root.refreshApplyingTier = targetTier
      root.refreshApplyingMode = targetMode
      refreshApplyProcess.command = ["wlr-randr", "--output", plan.output, "--mode", targetMode]
      refreshApplyProcess.running = true
      return
    }

    if (purpose.indexOf("switch:") === 0) {
      var nextTier = purpose.slice(7)
      if (desiredRefreshTier() !== nextTier || !root.refreshLowered) {
        Qt.callLater(root.reconcileRefreshRate)
        return
      }
      if (exitCode !== 0) {
        root.refreshLowerFailedThisIdle = true
        root.refreshFailedTier = nextTier
        Qt.callLater(root.reconcileRefreshRate)
        return
      }
      var switchCheck = IdleModel.shouldRestoreIdleRefresh(raw, root.refreshOutput, root.refreshIdleMode)
      if (!switchCheck.valid || !switchCheck.outputPresent) {
        root.refreshLowerFailedThisIdle = true
        root.refreshFailedTier = nextTier
        Qt.callLater(root.reconcileRefreshRate)
        return
      }
      if (!switchCheck.restore) {
        // Another actor changed the mode while lowered: preserve their choice
        // and do not re-lower during this idle cycle.
        logEvent("refresh-preserved", root.refreshOutput + " current=" + (switchCheck.currentMode || "none"))
        root.refreshManualOverrideThisIdle = true
        clearRefreshLoweredState()
        return
      }
      var nextMode = IdleModel.selectRefreshTierMode(raw, root.refreshOutput, root.refreshSavedRefresh, nextTier)
      if (!nextMode) {
        // No valid lower mode for this tier (e.g. 60/24 Hz panel entering media tier): restore saved mode.
        root.refreshApplyingTarget = "restore"
        root.refreshApplyingTier = "active"
        root.refreshApplyingMode = root.refreshSavedMode
        refreshApplyProcess.command = ["wlr-randr", "--output", root.refreshOutput, "--mode", root.refreshSavedMode]
        refreshApplyProcess.running = true
        return
      }
      if (nextMode === root.refreshIdleMode) {
        root.refreshLoweredTier = nextTier
        root.refreshLowerFailedThisIdle = false
        root.refreshFailedTier = ""
        Qt.callLater(root.reconcileRefreshRate)
        return
      }
      root.refreshApplyingTarget = "switch"
      root.refreshApplyingTier = nextTier
      root.refreshApplyingMode = nextMode
      refreshApplyProcess.command = ["wlr-randr", "--output", root.refreshOutput, "--mode", nextMode]
      refreshApplyProcess.running = true
      return
    }

    if (purpose === "verify-restore") {
      if (desiredRefreshTier() !== "active") {
        Qt.callLater(root.reconcileRefreshRate)
        return
      }
      if (exitCode !== 0) {
        scheduleRefreshRestoreRetry()
        return
      }
      var check = IdleModel.shouldRestoreIdleRefresh(raw, root.refreshOutput, root.refreshIdleMode)
      if (!check.valid || !check.outputPresent) {
        // Panel is temporarily absent or disabled: retain saved mode until it returns.
        scheduleRefreshRestoreRetry()
        return
      }
      if (!check.restore) {
        // Output is enabled and another actor changed its mode: preserve their choice.
        logEvent("refresh-preserved", root.refreshOutput + " current=" + (check.currentMode || "none"))
        clearRefreshLoweredState()
        return
      }
      root.refreshApplyingTarget = "restore"
      root.refreshApplyingTier = "active"
      root.refreshApplyingMode = root.refreshSavedMode
      refreshApplyProcess.command = ["wlr-randr", "--output", root.refreshOutput, "--mode", root.refreshSavedMode]
      refreshApplyProcess.running = true
    }
  }

  function handleRefreshApplyExited(exitCode) {
    var target = root.refreshApplyingTarget
    var appliedTier = root.refreshApplyingTier
    var appliedMode = root.refreshApplyingMode
    root.refreshApplyingTarget = ""
    root.refreshApplyingTier = ""
    root.refreshApplyingMode = ""
    if (target === "lower" || target === "switch") {
      if (exitCode === 0) {
        var prevMode = target === "switch" ? root.refreshIdleMode : root.refreshSavedMode
        root.refreshLowered = true
        root.refreshLoweredTier = appliedTier
        root.refreshIdleMode = appliedMode
        root.refreshLowerFailedThisIdle = false
        root.refreshFailedTier = ""
        root.refreshRestoreRetries = 0
        refreshRestoreRetryTimer.stop()
        logEvent("refresh-" + appliedTier, root.refreshOutput + " " + prevMode + " -> " + appliedMode)
        Qt.callLater(root.reconcileRefreshRate)
      } else {
        // Do not tight-loop on a rejected mode; wait for a new idle cycle or output change.
        logEvent("refresh-idle-failed", root.refreshOutput + " -> " + appliedMode + " exitCode=" + exitCode)
        root.refreshLowerFailedThisIdle = true
        root.refreshFailedTier = appliedTier
        if (target === "lower") {
          root.refreshSavedMode = ""
          root.refreshSavedRefresh = 0
          root.refreshIdleMode = ""
        }
        Qt.callLater(root.reconcileRefreshRate)
      }
      return
    }

    if (target === "restore") {
      if (exitCode === 0) {
        var restoredMode = root.refreshSavedMode
        var restoredOutput = root.refreshOutput
        clearRefreshLoweredState()
        logEvent("refresh-active", restoredOutput + " -> " + restoredMode)
        Qt.callLater(root.reconcileRefreshRate)
      } else {
        // Retain saved mode so a retry or subsequent activity can still restore it.
        logEvent("refresh-restore-failed", root.refreshOutput + " -> " + root.refreshSavedMode + " exitCode=" + exitCode)
        scheduleRefreshRestoreRetry()
      }
    }
  }

  onIdleRefreshEnabledChanged: {
    if (idleRefreshEnabled) retimeRefreshIdleMonitor()
    else if (!mediaRefreshEnabled) root.refreshManualOverrideThisIdle = false
    reconcileRefreshRate()
  }

  onMediaRefreshEnabledChanged: {
    if (mediaRefreshEnabled) retimeRefreshIdleMonitor()
    else if (!idleRefreshEnabled) root.refreshManualOverrideThisIdle = false
    reconcileRefreshRate()
  }

  onStayAwakeStateLoadedChanged: {
    if (stayAwakeStateLoaded && !refreshProbeConfirmed && !refreshProbeProcess.running) {
      root.refreshProbeRetries = 0
      startRefreshProbe("detect")
    }
  }

  function statusJson() {
    return JSON.stringify({
      enabled: root.idleEnabled,
      stayAwake: root.stayAwake,
      stayAwakeStateLoaded: root.stayAwakeStateLoaded,
      stayAwakeStatePath: root.stayAwakeStatePath,
      idle: idleMonitor.isIdle,
      inIdleCycle: root.idledThisCycle,
      screensaverStarted: root.screensaverStartedThisCycle,
      screensaver: root.screensaverTimeoutSeconds,
      lock: root.lockTimeoutSeconds,
      screensaverDelay: root.screensaverDelaySeconds,
      screenOff: root.screenOffTimeoutSeconds,
      powerdIdle: root.powerdIdleSeconds,
      powerdScreenOff: root.powerdScreenOffSeconds,
      powerdHeld: root.powerdHeld,
      timers: {
        idleMonitorRearm: idleMonitorRearmTimer.running,
        screensaver: screensaverTimer.running,
        screensaverLaunchGrace: screensaverLaunchGraceTimer.running
      },
      processes: {
        screensaver: screensaverProcess.running,
        wake: wakeProcess.running
      },
      refreshRate: {
        supported: root.idleRefreshSupported,
        mediaSupported: root.mediaRefreshSupported,
        enabled: root.idleRefreshEnabled || root.mediaRefreshEnabled,
        mediaAllowed: root.mediaRefreshAllowed,
        lowered: root.refreshLowered,
        tier: root.refreshLowered ? root.refreshLoweredTier : "active",
        timeout: root.idleRefreshTimeoutSeconds,
        output: root.refreshOutput,
        savedMode: root.refreshSavedMode,
        idleMode: root.refreshIdleMode
      },
      lastEvent: root.lastEvent,
      lastEventAt: root.lastEventAt
    })
  }

  function persistStayAwake(value) {
    var command = value
      ? "mkdir -p \"$HOME/.local/state/omarchy/indicators\" && touch \"$HOME/.local/state/omarchy/indicators/stay-awake\""
      : "rm -f \"$HOME/.local/state/omarchy/indicators/stay-awake\""

    if (stayAwakeStateWriter.running) {
      root.pendingStayAwakePersist = !!value
      root.hasPendingStayAwakePersist = true
      return
    }

    stayAwakeStateWriter.command = ["bash", "-lc", command]
    stayAwakeStateWriter.running = true
  }

  function refreshStayAwakeState() {
    if (!stayAwakeStateProbe.running) stayAwakeStateProbe.running = true
  }

  function applyStayAwake(value, persist, reason) {
    var enabled = !!value
    var changed = !root.stayAwakeStateLoaded || root.stayAwake !== enabled

    if (persist) persistStayAwake(enabled)

    root.stayAwake = enabled
    root.stayAwakeStateLoaded = true

    if (!changed) return enabled ? "disabled" : "enabled"

    logEvent("stay-awake", (enabled ? "enabled" : "disabled") + (reason ? " " + reason : ""))
    if (enabled) cancelIdleCycle("stay-awake")
    else Qt.callLater(root.handleIdleChanged)

    return enabled ? "disabled" : "enabled"
  }

  function setIdleEnabled(value) {
    return applyStayAwake(!value, true, "ipc")
  }

  // With both timeouts at 0 the monitor stops reporting, so nothing else would end a running cycle.
  onIdleTimersEnabledChanged: if (!idleTimersEnabled) cancelIdleCycle("idle-timers-disabled")

  IdleMonitor {
    id: idleMonitor
    enabled: root.idleEnabled && root.idleTimersEnabled && !idleMonitorRearmTimer.running
    respectInhibitors: true
    onIsIdleChanged: {
      root.handleIdleChanged()
      if (!isIdle) root.retimeIdleMonitor()
    }
  }

  Timer {
    id: idleMonitorRearmTimer
    interval: 150
    repeat: false
  }

  Timer {
    id: screensaverTimer
    repeat: false
    onTriggered: if (root.screensaverEnabled) root.launchScreensaver()
  }

  // omarchy-powerd's idle timer: the user's timeout, 0 for never (Stay
  // Awake, or idle.lock 0). It counts input on the devices itself and dims
  // ten seconds before; an idle inhibitor (a video, a game) is something only
  // the compositor knows, so while one holds this monitor up the shell says
  // `active` every holdSeconds. Should the shell hang or go, the pings stop
  // and the timer runs out as usual: the idle lock never waits for it.
  // The screen-off time (idle.blank) goes with it: the screen goes off that
  // long without input, unlocked, and locks at the lock's time (never, with
  // idle.lock 0). powerd keeps both timers; this only tells it the times.
  readonly property int powerdIdleSeconds: root.stayAwake || !root.lockEnabled ? 0 : root.lockTimeoutSeconds
  readonly property int powerdScreenOffSeconds: root.stayAwake ? 0 : root.screenOffTimeoutSeconds
  // Whichever of the two comes first is what an inhibitor has to hold off.
  readonly property int powerdFirstSeconds: IdleModel.firstIdleTimeout(root.powerdIdleSeconds, root.powerdScreenOffSeconds)
  readonly property int holdSeconds: IdleModel.powerdHoldSeconds(root.powerdFirstSeconds)
  readonly property bool powerdHeld: holdMonitor.enabled && !holdMonitor.isIdle
  onPowerdIdleSecondsChanged: if (root.stayAwakeStateLoaded) root.tellPowerd()
  onPowerdScreenOffSecondsChanged: if (root.stayAwakeStateLoaded) root.tellPowerd()

  property bool powerdTellPending: false
  function tellPowerd() {
    if (powerdProcess.running) {
      root.powerdTellPending = true
      return
    }
    root.powerdTellPending = false
    powerdProcess.command = ["/usr/libexec/omarchy-powerctl",
      (root.powerdHeld ? "active " : "idle-config ") + root.powerdIdleSeconds + " " + root.powerdScreenOffSeconds]
    powerdProcess.running = true
  }

  IdleMonitor {
    id: holdMonitor
    timeout: root.holdSeconds
    respectInhibitors: true
    enabled: root.powerdFirstSeconds > 0
  }

  // Also repeats the timeout, for a daemon restarted since (an update).
  Timer {
    interval: root.holdSeconds * 1000
    repeat: true
    triggeredOnStart: true
    running: root.stayAwakeStateLoaded
    onTriggered: root.tellPowerd()
  }
  Process {
    id: powerdProcess
    onExited: if (root.powerdTellPending) Qt.callLater(root.tellPowerd)
  }

  // On displays that advertise lower refresh rates (>= 24 Hz) at their active
  // resolution, step down after brief inactivity and restore on the first
  // input: >= 24 Hz when uninhibited and idle, or >= 30 Hz during hands-off
  // video playback / Stay Awake while in the power-saver profile. Stays
  // disabled on single-mode panels.
  IdleMonitor {
    id: refreshIdleMonitor
    enabled: root.idleRefreshEnabled && !refreshIdleMonitorRearmTimer.running
    respectInhibitors: true
    onIsIdleChanged: {
      if (!isIdle) {
        root.refreshLowerFailedThisIdle = false
        root.refreshFailedTier = ""
        if (root.desiredRefreshTier() === "active") root.refreshManualOverrideThisIdle = false
        root.refreshRestoreRetries = 0
        root.retimeRefreshIdleMonitor()
      }
      root.reconcileRefreshRate()
    }
  }

  IdleMonitor {
    id: mediaRefreshIdleMonitor
    enabled: root.mediaRefreshEnabled && !mediaRefreshIdleMonitorRearmTimer.running
    respectInhibitors: false
    onIsIdleChanged: {
      if (!isIdle) {
        root.refreshLowerFailedThisIdle = false
        root.refreshFailedTier = ""
        if (root.desiredRefreshTier() === "active") root.refreshManualOverrideThisIdle = false
        root.refreshRestoreRetries = 0
        root.retimeRefreshIdleMonitor()
      }
      root.reconcileRefreshRate()
    }
  }

  Connections {
    target: Quickshell
    ignoreUnknownSignals: true
    function onScreensChanged() {
      root.refreshLowerFailedThisIdle = false
      root.refreshFailedTier = ""
      root.refreshManualOverrideThisIdle = false
      root.refreshRestoreRetries = 0
      if (!root.refreshLowered) {
        root.refreshProbeConfirmed = false
        root.refreshProbeRetries = 0
        root.startRefreshProbe("detect")
      }
      root.reconcileRefreshRate()
    }
  }

  Timer {
    id: refreshIdleMonitorRearmTimer
    interval: 150
    repeat: false
  }

  Timer {
    id: mediaRefreshIdleMonitorRearmTimer
    interval: 150
    repeat: false
  }

  Timer {
    id: refreshProbeRetryTimer
    interval: 3000
    repeat: false
    onTriggered: if (!root.refreshProbeConfirmed) root.startRefreshProbe("detect")
  }

  Timer {
    id: refreshRestoreRetryTimer
    interval: 2000
    repeat: false
    onTriggered: root.reconcileRefreshRate()
  }

  Process {
    id: refreshProbeProcess
    command: ["wlr-randr", "--json"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        root.refreshProbeText = text
        root.refreshProbeStreamDone = true
        root.maybeFinishRefreshProbe()
      }
    }
    onExited: function(exitCode) {
      root.refreshProbeExitCode = exitCode
      root.refreshProbeExited = true
      root.maybeFinishRefreshProbe()
    }
  }

  Process {
    id: refreshApplyProcess
    onExited: function(exitCode) { root.handleRefreshApplyExited(exitCode) }
  }

  Timer {
    id: screensaverLaunchGraceTimer
    interval: 3000
    repeat: false
    onTriggered: {
      if (root.idleEnabled && root.idledThisCycle && root.screensaverStartedThisCycle && !idleMonitor.isIdle) root.userReturned()
    }
  }

  Process {
    id: screensaverProcess
    onExited: function(exitCode, exitStatus) {
      root.logEvent("process-exit", "screensaver exitCode=" + exitCode + " status=" + exitStatus)
      root.handleScreensaverExited()
    }
  }
  Process {
    id: screensaverStopProcess
    command: ["pkill", "-f", "[/]usr/lib/omarchy-screensaver/omarchy-screensaver"]
  }
  Process {
    id: wakeProcess
    onExited: function(exitCode, exitStatus) { root.logEvent("process-exit", "wake exitCode=" + exitCode + " status=" + exitStatus) }
  }

  Process {
    id: stayAwakeStateProbe
    command: ["bash", "-c", "mkdir -p \"$HOME/.local/state/omarchy/indicators\"; if [[ -f $HOME/.local/state/omarchy/indicators/stay-awake ]]; then echo yes; else echo no; fi"]
    stdout: SplitParser {
      onRead: function(line) { root.applyStayAwake(String(line).trim() === "yes", false, "state-file") }
    }
    onExited: function() { stayAwakeStateDirWatcher.reload() }
  }

  Process {
    id: stayAwakeStateWriter
    onExited: function() {
      if (root.hasPendingStayAwakePersist) {
        var pending = root.pendingStayAwakePersist
        root.hasPendingStayAwakePersist = false
        root.persistStayAwake(pending)
        return
      }

      root.refreshStayAwakeState()
    }
  }

  FileView {
    id: stayAwakeStateDirWatcher
    path: root.stayAwakeStateDir
    watchChanges: true
    printErrors: false
    onFileChanged: root.refreshStayAwakeState()
  }

  AfterStartup { onTriggered: root.startRefreshProbe("detect") }

  Component.onCompleted: {
    logEvent("service-ready")
    retimeIdleMonitor()
    retimeRefreshIdleMonitor()
    refreshStayAwakeState()
  }

  Component.onDestruction: {
    var mayBeLowered = root.refreshLowered || root.refreshApplyingTarget === "lower" || root.refreshApplyingTarget === "switch"
    var ownedModes = []
    if (root.refreshIdleMode) ownedModes.push(root.refreshIdleMode)
    if (root.refreshApplyingTarget === "switch" && root.refreshApplyingMode && ownedModes.indexOf(root.refreshApplyingMode) === -1) {
      ownedModes.push(root.refreshApplyingMode)
    }
    if (refreshApplyProcess.running) refreshApplyProcess.running = false
    if (mayBeLowered && root.refreshOutput && root.refreshSavedMode && ownedModes.length > 0) {
      // Re-verify the output's mode before every attempt so manual mode changes
      // are preserved, and retry transient restore failures within a bound.
      var script =
        "import json, subprocess, sys, time\n" +
        "out, saved, inflight = sys.argv[1:4]\n" +
        "owned = set(sys.argv[4:])\n" +
        "tries = 6\n" +
        "restored = False\n" +
        "for i in range(tries):\n" +
        "  try:\n" +
        "    data = json.loads(subprocess.check_output(['wlr-randr', '--json'], text=True, timeout=3))\n" +
        "  except Exception:\n" +
        "    if i + 1 < tries: time.sleep(0.1)\n" +
        "    continue\n" +
        "  cur = None\n" +
        "  for o in data:\n" +
        "    if o.get('name') == out and o.get('enabled'):\n" +
        "      for m in o.get('modes') or []:\n" +
        "        if m.get('current'):\n" +
        "          hz = ('%.3f' % float(m['refresh'])).rstrip('0').rstrip('.')\n" +
        "          cur = '%sx%s@%sHz' % (m['width'], m['height'], hz)\n" +
        "          break\n" +
        "  if cur in owned:\n" +
        "    try:\n" +
        "      res = subprocess.run(['wlr-randr', '--output', out, '--mode', saved], timeout=3)\n" +
        "      if res.returncode == 0:\n" +
        "        restored = True\n" +
        "        if inflight != '1' or len(owned) <= 1:\n" +
        "          break\n" +
        "    except Exception:\n" +
        "      pass\n" +
        "  elif cur is not None:\n" +
        "    if (restored and not (inflight == '1' and len(owned) > 1 and cur == saved)) or inflight != '1':\n" +
        "      break\n" +
        "  if i + 1 < tries:\n" +
        "    time.sleep(0.1)\n"
      var args = [
        "python3", "-c", script,
        root.refreshOutput, root.refreshSavedMode,
        root.refreshApplyingTarget !== "" ? "1" : "0"
      ].concat(ownedModes)
      Quickshell.execDetached(args)
    }
  }

  ShellIpc {
    target: "idle"

    function status(): string {
      return root.statusJson()
    }

    function debug(): string {
      return root.statusJson()
    }

    function enable(): string {
      return root.setIdleEnabled(true)
    }

    function disable(): string {
      return root.setIdleEnabled(false)
    }

    function toggle(): string {
      return root.setIdleEnabled(!root.idleEnabled)
    }
  }
}

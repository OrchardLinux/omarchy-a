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
  readonly property int defaultIdleRefreshSeconds: 5
  readonly property var idleConfig: shell && shell.shellConfig && shell.shellConfig.idle
    ? shell.shellConfig.idle : (shell && shell.idleConfig ? shell.idleConfig : ({}))
  readonly property int screensaverTimeoutSeconds: secondsFromConfig(idleConfig.screensaver, defaultScreensaverSeconds)
  readonly property int lockTimeoutSeconds: secondsFromConfig(idleConfig.lock, defaultLockSeconds)
  readonly property int idleRefreshTimeoutSeconds: secondsFromConfig(idleConfig.refreshRate, defaultIdleRefreshSeconds)
  readonly property bool screensaverEnabled: screensaverTimeoutSeconds > 0
  readonly property bool lockEnabled: lockTimeoutSeconds > 0
  readonly property bool idleTimersEnabled: screensaverEnabled || lockEnabled
  readonly property int firstIdleTimeoutSeconds: IdleModel.firstIdleTimeout(screensaverTimeoutSeconds, lockTimeoutSeconds)
  readonly property int screensaverDelaySeconds: IdleModel.delayAfterFirstIdle(screensaverTimeoutSeconds, firstIdleTimeoutSeconds)
  readonly property int lockDelaySeconds: IdleModel.delayAfterFirstIdle(lockTimeoutSeconds, firstIdleTimeoutSeconds)
  readonly property bool idleEnabled: stayAwakeStateLoaded && !stayAwake && !appInhibited
  readonly property bool idleRefreshEnabled: idleEnabled && idleRefreshSupported && idleRefreshTimeoutSeconds > 0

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
    if (refreshIdleMonitor.isIdle || refreshIdleMonitor.timeout === timeout) return

    refreshIdleMonitor.timeout = timeout
    if (root.idleRefreshEnabled) {
      root.logEvent("refresh-monitor-rearm", "timeout=" + timeout)
      refreshIdleMonitorRearmTimer.restart()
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
  property bool refreshProbeConfirmed: false
  property bool refreshLowered: false
  property bool refreshLowerFailedThisIdle: false
  property string refreshOutput: ""
  property string refreshSavedMode: ""
  property string refreshIdleMode: ""
  property string refreshApplyingTarget: ""
  property string refreshProbePurpose: ""
  property bool refreshProbeExited: false
  property bool refreshProbeStreamDone: false
  property int refreshProbeExitCode: -1
  property string refreshProbeText: ""
  property int refreshProbeRetries: 0
  property int refreshRestoreRetries: 0
  property string lastEvent: "starting"
  property string lastEventAt: ""
  // Apps holding org.freedesktop.ScreenSaver inhibits. They suppress idle like
  // stay-awake without writing the user's stay-awake toggle.
  property var appInhibitors: []
  readonly property bool appInhibited: appInhibitors.length > 0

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

  function lockSystem(reason) {
    logEvent("lock-system", reason || "requested")
    screensaverTimer.stop()
    lockTimer.stop()
    screensaverLaunchGraceTimer.stop()
    root.idledThisCycle = false
    root.screensaverStartedThisCycle = false
    runProcess(lockProcess, "lock", Quickshell.env("OMARCHY_TOUCH_MODE") === "1" ? "/usr/libexec/omarchy-powerctl idle" : "omarchy-system-lock")
  }

  function startIdleCycle() {
    if (root.idledThisCycle) {
      logEvent("idle-cycle-already-running")
      return
    }

    logEvent("idle-cycle-start", "screensaver=" + root.screensaverTimeoutSeconds + " lock=" + root.lockTimeoutSeconds)
    root.idledThisCycle = true
    root.screensaverStartedThisCycle = false

    // Set this cycle's deadlines once: a bound interval would restart a pending
    // timer from the moment shell.json changes, locking early or late.
    if (root.screensaverEnabled) {
      if (root.screensaverDelaySeconds === 0) launchScreensaver()
      else {
        screensaverTimer.interval = root.screensaverDelaySeconds * 1000
        screensaverTimer.restart()
      }
    }

    if (root.lockEnabled) {
      if (root.lockDelaySeconds === 0) lockSystem("lock-timeout-immediate")
      else {
        lockTimer.interval = root.lockDelaySeconds * 1000
        lockTimer.restart()
      }
    }
  }

  function cancelIdleCycle(reason) {
    logEvent("idle-cycle-cancel", reason || "requested")
    screensaverTimer.stop()
    lockTimer.stop()
    screensaverLaunchGraceTimer.stop()

    if (root.idledThisCycle) runProcess(wakeProcess, "wake", "omarchy-system-wake")

    root.idledThisCycle = false
    root.screensaverStartedThisCycle = false
  }

  function handleActiveSignal() {
    // Only powerd's idle-grace state accepts this wake; a locked dark screen
    // still ignores incidental activity after the grace window has expired.
    if (Quickshell.env("OMARCHY_TOUCH_MODE") === "1")
      runProcess(wakeProcess, "idle-grace-input", "/usr/libexec/omarchy-powerctl input")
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

  function reconcileRefreshRate() {
    if (refreshProbeProcess.running || refreshApplyProcess.running) return

    var wantLowered = root.idleRefreshEnabled && refreshIdleMonitor.isIdle
    if (wantLowered && !root.refreshLowered && !root.refreshLowerFailedThisIdle) {
      refreshRestoreRetryTimer.stop()
      startRefreshProbe("lower")
    } else if (!wantLowered && root.refreshLowered) {
      if (!root.refreshOutput || !root.refreshSavedMode || !root.refreshIdleMode) {
        root.refreshLowered = false
        root.refreshSavedMode = ""
        root.refreshIdleMode = ""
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
      Qt.callLater(root.reconcileRefreshRate)
      return
    }

    if (purpose === "lower") {
      if (!(root.idleRefreshEnabled && refreshIdleMonitor.isIdle) || root.refreshLowered || root.refreshLowerFailedThisIdle) {
        Qt.callLater(root.reconcileRefreshRate)
        return
      }
      if (exitCode !== 0) {
        root.refreshLowerFailedThisIdle = true
        return
      }
      var plan = IdleModel.selectIdleRefreshPlan(raw)
      if (!plan.valid || !plan.hasEnabledInternal) {
        root.refreshLowerFailedThisIdle = true
        return
      }
      root.idleRefreshSupported = plan.supported
      if (!plan.idleMode || !plan.output) return

      root.refreshOutput = plan.output
      root.refreshSavedMode = plan.activeMode
      root.refreshIdleMode = plan.idleMode
      root.refreshApplyingTarget = "lower"
      refreshApplyProcess.command = ["wlr-randr", "--output", plan.output, "--mode", plan.idleMode]
      refreshApplyProcess.running = true
      return
    }

    if (purpose === "verify-restore") {
      if (root.idleRefreshEnabled && refreshIdleMonitor.isIdle) return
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
        root.refreshLowered = false
        root.refreshSavedMode = ""
        root.refreshIdleMode = ""
        root.refreshRestoreRetries = 0
        refreshRestoreRetryTimer.stop()
        Qt.callLater(root.reconcileRefreshRate)
        return
      }
      root.refreshApplyingTarget = "restore"
      refreshApplyProcess.command = ["wlr-randr", "--output", root.refreshOutput, "--mode", root.refreshSavedMode]
      refreshApplyProcess.running = true
    }
  }

  function handleRefreshApplyExited(exitCode) {
    var target = root.refreshApplyingTarget
    root.refreshApplyingTarget = ""
    if (target === "lower") {
      if (exitCode === 0) {
        root.refreshLowered = true
        root.refreshLowerFailedThisIdle = false
        root.refreshRestoreRetries = 0
        refreshRestoreRetryTimer.stop()
        logEvent("refresh-idle", root.refreshOutput + " " + root.refreshSavedMode + " -> " + root.refreshIdleMode)
        Qt.callLater(root.reconcileRefreshRate)
      } else {
        // Do not tight-loop on a rejected mode; wait for a new idle cycle or output change.
        logEvent("refresh-idle-failed", root.refreshOutput + " -> " + root.refreshIdleMode + " exitCode=" + exitCode)
        root.refreshLowerFailedThisIdle = true
        root.refreshSavedMode = ""
        root.refreshIdleMode = ""
      }
      return
    }

    if (target === "restore") {
      if (exitCode === 0) {
        var restoredMode = root.refreshSavedMode
        var restoredOutput = root.refreshOutput
        root.refreshLowered = false
        root.refreshSavedMode = ""
        root.refreshIdleMode = ""
        root.refreshRestoreRetries = 0
        refreshRestoreRetryTimer.stop()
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
    reconcileRefreshRate()
  }

  onIdleEnabledChanged: {
    if (idleEnabled && !refreshProbeConfirmed && !refreshProbeProcess.running) {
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
      appInhibitors: root.appInhibitors,
      idle: idleMonitor.isIdle,
      inIdleCycle: root.idledThisCycle,
      screensaverStarted: root.screensaverStartedThisCycle,
      screensaver: root.screensaverTimeoutSeconds,
      lock: root.lockTimeoutSeconds,
      screensaverDelay: root.screensaverDelaySeconds,
      lockDelay: root.lockDelaySeconds,
      timers: {
        idleMonitorRearm: idleMonitorRearmTimer.running,
        screensaver: screensaverTimer.running,
        lock: lockTimer.running,
        screensaverLaunchGrace: screensaverLaunchGraceTimer.running
      },
      processes: {
        screensaver: screensaverProcess.running,
        lock: lockProcess.running,
        wake: wakeProcess.running
      },
      refreshRate: {
        supported: root.idleRefreshSupported,
        enabled: root.idleRefreshEnabled,
        lowered: root.refreshLowered,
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

  function applyAppInhibitors(line) {
    var inhibitors
    try {
      inhibitors = JSON.parse(line).inhibitors
    } catch (error) {
      return
    }
    if (!Array.isArray(inhibitors)) return

    logEvent("app-inhibitors", inhibitors.map(function(inhibitor) { return inhibitor.app }).join(", ") || "none")
    root.appInhibitors = inhibitors
  }

  onAppInhibitedChanged: {
    if (appInhibited) {
      if (screensaverProcess.running) screensaverProcess.running = false
      if (root.screensaverStartedThisCycle) screensaverStopProcess.running = true
      cancelIdleCycle("app-inhibit")
    } else {
      Qt.callLater(root.handleIdleChanged)
    }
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

  // Dim ten seconds before the lock, as a warning a touch cancels (iPadOS
  // does the same). The power daemon serializes dim/ALS/off; any input
  // restores the brightness from before the dim.
  IdleMonitor {
    id: dimMonitor
    timeout: Math.max(1, root.lockTimeoutSeconds - 10)
    enabled: Quickshell.env("OMARCHY_TOUCH_MODE") === "1" && root.idleEnabled && root.lockEnabled
    onIsIdleChanged: {
      dimProcess.command = ["/usr/libexec/omarchy-powerctl", isIdle ? "dim" : "undim"]
      dimProcess.running = true
    }
  }
  Process { id: dimProcess }

  // On displays that advertise lower refresh rates (>= 24 Hz) at their active
  // resolution, step down after brief inactivity and restore on the first
  // input. Respects Wayland idle inhibitors (video playback, games) and Stay
  // Awake, and stays disabled on single-mode panels.
  IdleMonitor {
    id: refreshIdleMonitor
    enabled: root.idleRefreshEnabled && !refreshIdleMonitorRearmTimer.running
    respectInhibitors: true
    onIsIdleChanged: {
      if (!isIdle) {
        root.refreshLowerFailedThisIdle = false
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
    id: lockTimer
    repeat: false
    onTriggered: {
      if (!root.idleEnabled || !root.idledThisCycle || !root.lockEnabled) return
      // A deadline inside the launch grace must not lock a user who is already back.
      if (root.screensaverStartedThisCycle && screensaverLaunchGraceTimer.running && !idleMonitor.isIdle) root.userReturned()
      else root.lockSystem("lock-timeout")
    }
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
    id: lockProcess
    onExited: function(exitCode, exitStatus) { root.logEvent("process-exit", "lock exitCode=" + exitCode + " status=" + exitStatus) }
  }
  Process {
    id: wakeProcess
    onExited: function(exitCode, exitStatus) { root.logEvent("process-exit", "wake exitCode=" + exitCode + " status=" + exitStatus) }
  }

  Process {
    id: screensaverInhibitService
    command: ["/usr/bin/python3", Quickshell.env("OMARCHY_PATH") + "/shell/plugins/services/idle/screensaver.py"]
    // The helper exits when this pipe closes, so it cannot outlive the shell.
    stdinEnabled: true
    running: true
    stdout: SplitParser {
      onRead: function(line) { root.applyAppInhibitors(line) }
    }
    onExited: function(exitCode, exitStatus) {
      root.logEvent("process-exit", "screensaver-inhibit exitCode=" + exitCode + " status=" + exitStatus)
      root.appInhibitors = []
      if (exitCode !== 78) screensaverInhibitRestart.restart()
    }
  }

  Timer {
    id: screensaverInhibitRestart
    interval: 5000
    repeat: false
    onTriggered: screensaverInhibitService.running = true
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

  Component.onCompleted: {
    logEvent("service-ready")
    retimeIdleMonitor()
    retimeRefreshIdleMonitor()
    refreshStayAwakeState()
    startRefreshProbe("detect")
  }

  Component.onDestruction: {
    var mayBeLowered = root.refreshLowered || root.refreshApplyingTarget === "lower"
    if (mayBeLowered && root.refreshOutput && root.refreshSavedMode && root.refreshIdleMode) {
      // Re-verify the output's mode before every attempt so manual mode changes
      // are preserved, and retry transient restore failures within a bound.
      var script =
        "import json, subprocess, sys, time\n" +
        "out, idle, saved, inflight = sys.argv[1:5]\n" +
        "tries = 6\n" +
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
        "  if cur == idle:\n" +
        "    try:\n" +
        "      res = subprocess.run(['wlr-randr', '--output', out, '--mode', saved], timeout=3)\n" +
        "      if res.returncode == 0:\n" +
        "        break\n" +
        "    except Exception:\n" +
        "      pass\n" +
        "  elif cur is not None and inflight != '1':\n" +
        "    break\n" +
        "  if i + 1 < tries:\n" +
        "    time.sleep(0.1)\n"
      Quickshell.execDetached([
        "python3", "-c", script,
        root.refreshOutput, root.refreshIdleMode, root.refreshSavedMode,
        root.refreshApplyingTarget !== "" ? "1" : "0"
      ])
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
      return root.setIdleEnabled(root.stayAwake)
    }
  }
}

# Snake

Snake for Omarchy on a phone: swipe anywhere to steer, tap to play. Pure QML
run by `qml6`, with no build step and no browser, in your Omarchy theme's
colors and font.

| Input | Does |
|---|---|
| Swipe, arrows, WASD | Steer (a new game waits for the first swipe) |
| Tap, Space | Play, pause, play again |
| Q | Quit |
| ? | Show the controls |

`bin/install` installs it for the current user (`~/.local/share/snake` and a
launcher entry). `bin/test` runs the rules' tests with node.

Made for omarchy-a on an iPhone 6: Qt Quick's software renderer
(`QT_QUICK_BACKEND=software`) keeps it near 75 MB on a device with no GPU
driver, and the launcher's `StartupWMClass` matches qml6's window name, so
the home screen brings a running game back rather than starting another.

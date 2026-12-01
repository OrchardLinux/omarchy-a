# N42 session helper trial

Run these commands from the native-helper worktree in Bash on the Mac. The SSH settings are the ones used by the N42 Linux flight. They assume a running labwc session, root SSH over USB and the armv7h build in `out/armv7h`. On another device use its SSH transport and the binary matching its architecture.

```bash
set -e
keydir=../a6-n42-ncm
n42=(ssh -i "$keydir/n42_ed25519" -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes
     -o UserKnownHostsFile="$keydir/known_hosts" -o ConnectTimeout=10 root@172.16.43.1)
stage=$(mktemp -d)
trial=$("${n42[@]}" 'mktemp -d /var/tmp/native-session.XXXXXX')
echo "Keep this phone path for rollback: $trial"
cp tools/measure-session-helpers "$stage/"
cp out/armv7h/omarchy-session-helper "$stage/"
```

Merge the notification change with the phone's installed powerd to retain any N42 power fixes. The existing packaged autostart can keep calling both compatibility names. This trial also keeps local autostart additions.

```bash
"${n42[@]}" 'cat /usr/libexec/omarchy-powerd' > "$stage/powerd.original"
git show 60f936c:system/overlay/usr/libexec/omarchy-powerd > "$stage/powerd.base"
git merge-file -p "$stage/powerd.original" "$stage/powerd.base" \
    system/overlay/usr/libexec/omarchy-powerd > "$stage/omarchy-powerd"
cp desktop/configuration/auto-brightness "$stage/arch-ipad-auto-brightness"
cp desktop/configuration/rotate-output "$stage/arch-ipad-rotate-output"
cp desktop/shell/bin/omarchy-keyboard "$stage/"
COPYFILE_DISABLE=1 tar -C "$stage" -cf - . | "${n42[@]}" "tar -C '$trial' -xf -"
```

Tap a field once and dismiss the keyboard to start the old listener. Use the same light setting, shell layout, ambient light, orientation and charger state for both measurements. Sample with the panel lit and the scene settled. Repeat each sample in the dark with the same suspend inhibitor on both revisions.

```bash
"${n42[@]}" "python3 '$trial/measure-session-helpers' old"
```

Install from the USB session. Restarting greetd ends the current graphical session.

```bash
"${n42[@]}" "cd '$trial' && bash -se" <<'INSTALL'
cmp powerd.original /usr/libexec/omarchy-powerd
test ! -e /usr/libexec/omarchy-session-helper
mkdir backup
for f in /usr/libexec/{omarchy-powerd,arch-ipad-auto-brightness,arch-ipad-rotate-output} \
         /usr/share/omarchy/bin/omarchy-keyboard; do
    cp -a --parents "$f" backup/
done
systemctl stop greetd
for f in /usr/libexec/{omarchy-session-helper,arch-ipad-auto-brightness,arch-ipad-rotate-output,omarchy-powerd} \
         /usr/share/omarchy/bin/omarchy-keyboard; do
    install -m755 "${f##*/}" "$f.native-new"
    mv -f "$f.native-new" "$f"
done
systemctl restart omarchy-powerd
systemctl start greetd
INSTALL
```

After login, tap and dismiss the keyboard and let the scene settle again.

```bash
"${n42[@]}" "python3 '$trial/measure-session-helpers' native"
```

The acceptance threshold is 6,144 KiB RSS for the single resident policy PID. Subtract native PSS from summed old PSS for the estimated physical-memory saving. CPU is the change in user and system ticks divided by elapsed time on one core. The sample excludes powerd, wvkbd and the sensor service.

## Functional checks

Run the user commands inside the graphical session and observe the panel and touch input.

- Enable ALS with `omarchy-auto-brightness on`. Brighten and shade the sensor. Check the fade and `omarchy-auto-brightness status`. Darken with the power button, change the light, then wake. Expect a dark hold, released light claim, and adjustment after the one-second wake settle. To inspect claims and property reads during this check, run `sudo busctl monitor --system net.hadess.SensorProxy` from another terminal. With direct IIO selected, `sudo strace -e openat -p PID` should show zero illuminance attribute opens while dark. Stop tracing before measuring CPU.
- Set `omarchy-brightness-display --no-osd 35%` with ALS active. Check that the selected level holds for the configured override interval (30 s by default), then automatic adjustment resumes.
- Run `omarchy-rotation-lock on`, turn through 180°, wait, then run `omarchy-rotation-lock off`. Expect one final transform and matching touch coordinates without moving the phone again.
- Tap a text field, run `omarchy-keyboard hold`, move focus away, then run `omarchy-keyboard release`. The keyboard should stay open during hold and hide after release if no field returns. Also check manual show/hide, a drag, and typing on a physical keyboard.
- Run `sudo systemctl restart iio-sensor-proxy`. Check that the keyboard still works, lux and orientation return, and the native PID stays the same.

## Rollback

In the same Mac shell, or after setting `trial` to the phone path printed during staging, restore the saved files and start a fresh session.

```bash
"${n42[@]}" "cd '$trial' && bash -se" <<'ROLLBACK'
test -f backup/usr/libexec/omarchy-powerd
systemctl stop greetd
for f in /usr/libexec/{omarchy-powerd,arch-ipad-auto-brightness,arch-ipad-rotate-output} \
         /usr/share/omarchy/bin/omarchy-keyboard; do
    cp -a "backup$f" "$f.rollback"
    mv -f "$f.rollback" "$f"
done
rm -f /usr/libexec/omarchy-session-helper
systemctl restart omarchy-powerd
systemctl start greetd
ROLLBACK
```

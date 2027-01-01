echo "Keep the labwc menu closed when a tap misses the shell"

# Only change the two stock files shipped before and after the Recents key.
# Leave custom bindings and linked files alone. Labwc reads this at login.
rc="$HOME/.config/labwc/rc.xml"
[[ -f $rc && ! -L $rc ]] || exit 0
digest=$(sha256sum < "$rc")
case ${digest%% *} in
  f4e1f6648596113df73b337a984da76e13ff9da60fa286f5f1b144194eec0df1|\
  abbe1ae3b25d4895e00be497a6b35e528eb31b5a91ba6cb79b813c32bf2afe94) ;;
  *) exit 0 ;;
esac

tmp=$(mktemp "$rc.XXXXXX")
trap 'rm -f -- "$tmp"' EXIT
cp -p "$rc" "$tmp"
sed '$d' "$rc" > "$tmp"
cat >> "$tmp" <<'XML'
  <mouse>
    <default />
    <!-- A tap outside any window can reach Root while the shell restarts. -->
    <context name="Root">
      <mousebind button="Left" action="Press"><action name="None" /></mousebind>
      <mousebind button="Right" action="Press"><action name="None" /></mousebind>
      <mousebind button="Middle" action="Press"><action name="None" /></mousebind>
    </context>
  </mouse>
</labwc_config>
XML
# A concurrent edit takes priority.
[[ ! -L $rc && $(sha256sum < "$rc") == "$digest" ]] || exit 0
mv -- "$tmp" "$rc"

#!/bin/bash

# Prints the wallpaper the shell should decode: a copy of the image at the
# size the screen needs, made once and kept in the user's cache, or the
# original when no copy is needed or none can be made. Qt's WebP reader
# decodes a stock wallpaper (6688x3764) at full size, about 100 MB, before
# scaling it down; libvips reads it already shrunk, and the shell then
# decodes only the small copy.
#
#   wallpaper-copy.sh <image> <width> <height> [crop]
#
# The copy covers width x height (Wallpaper.decodeSize's size, in physical
# pixels) at the image's own aspect; with crop it is cut to exactly that box,
# as on a tablet, where every surface shows only the square on the screen's
# longer edge. Copies are named by the image's path, mtime and size and the
# box, so a changed file or screen makes a new one.
set -uo pipefail

source=${1:-} width=${2:-} height=${3:-} crop=${4:-}
encoder=${OMARCHY_PATH:-/usr/share/omarchy}/bin/omarchy-wallpaper-etc2
# Whether the GPU draws the shell and reads ETC2 textures, which take an eighth
# of the memory. The SGX and the Mali-400 (lima) know only the older ETC1, and
# Qt's software renderer reads no textures at all.
takes_etc2() {
  local driver
  [[ ${QT_QUICK_BACKEND:-} != software && -x $encoder ]] || return
  for driver in "${OMARCHY_DRM_ROOT:-/sys/class/drm}"/renderD*/device/driver; do
    case $(readlink -f -- "$driver") in */apple-sgx | */lima) return 1 ;; esac
  done
}
original() { printf '%s\n' "$source"; exit 0; }

[[ -f $source && $width =~ ^[1-9][0-9]*$ && $height =~ ^[1-9][0-9]*$ ]] || original
command -v vips >/dev/null && command -v vipsheader >/dev/null || original
real=$(realpath -- "$source" 2>/dev/null) || original
signature=$(stat -Lc '%Y:%s' -- "$real" 2>/dev/null) || original
image_width=$(vipsheader -f width -- "$real" 2>/dev/null) || original
image_height=$(vipsheader -f height -- "$real" 2>/dev/null) || original
bands=$(vipsheader -f bands -- "$real" 2>/dev/null) || original
[[ $image_width =~ ^[1-9][0-9]*$ && $image_height =~ ^[1-9][0-9]*$ ]] || original

# Already no larger than the box on one side: decoding it costs no more than a copy.
((image_width > width && image_height > height)) || original

cache_dir=${XDG_CACHE_HOME:-$HOME/.cache}/omarchy/wallpaper
key=$(printf '%s\n%s\n%sx%s %s\n' "$real" "$signature" "$width" "$height" "$crop" | sha256sum | cut -c1-32)
# Opaque photos as JPEG, on a tablet as a compressed texture; an image with
# transparency keeps it as PNG.
extension=jpg options='[Q=90]'
if [[ $bands == 2 || $bands == 4 ]]; then extension=png options=''
elif [[ $bands == 3 && -n $crop ]] && takes_etc2; then extension=ktx options=''; fi
copy=$cache_dir/$key.$extension

if [[ ! -s $copy ]]; then
  mkdir -p -- "$cache_dir" 2>/dev/null || original
  temporary=$cache_dir/.$key.$$.$extension
  trap 'rm -f -- "$temporary"' EXIT
  # thumbnail fits the image inside the box it is given: the side that must
  # cover is fixed, the other left free. EXIF rotation is left alone, as Qt
  # leaves it.
  if [[ -n $crop ]]; then
    size=("$width" --height "$height" --crop centre)
  elif ((width * image_height >= height * image_width)); then
    size=("$width" --height 1000000)
  else
    size=(1000000 --height "$height")
  fi
  if [[ $extension == ktx ]]; then
    timeout -k 5 60 vips thumbnail "$real" .ppm "${size[@]}" --no-rotate 2>/dev/null \
      | "$encoder" > "$temporary"
  else
    timeout -k 5 60 vips thumbnail "$real" "$temporary$options" "${size[@]}" --no-rotate 2>/dev/null
  fi && [[ -s $temporary ]] && mv -f -- "$temporary" "$copy" || original
  # Keep the newest few: a theme's other backgrounds and the last screens.
  ls -1t -- "$cache_dir"/*.{jpg,png,ktx} 2>/dev/null | tail -n +17 \
    | while IFS= read -r old; do rm -f -- "$old"; done
fi

printf '%s\n' "$copy"

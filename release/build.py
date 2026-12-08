#!/usr/bin/env python3
"""Produce one release of one architecture: the root as a block image, its logo, and the manifest naming them.

The root image holds no kernel. The installer takes the kernel, modules, DTBs,
initrd, install tools, board data and loaders from the Orchard build the user
chose and writes the platform layer into the root (orchard
docs/boot-contract.md). A release has one root: aarch64 for orchard's arm64
platforms, armv7h for its 32-bit ones (a release of its own).
"""
import argparse
import json
from pathlib import Path
import shutil

from .public_root import build as build_root, sha
from release import snapshot
from release.architecture import platform_arch, validate
from release.manifests import write as write_manifests

ARCHITECTURES = ('aarch64', 'armv7h')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    for name in ('base', 'base-receipt', 'splash', 'logo', 'busybox', 'dropbear', 'dropbearkey', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--architecture', choices=ARCHITECTURES, default='aarch64', help="the root's architecture")
    parser.add_argument('--orchard', type=Path, help='the orchard snapshot (default: ORCHARD_CHECKOUT)')
    parser.add_argument('--inputs', type=Path, help="orchard's inputs document (orchard build hands it over); "
                        "names the snapshot's revision where the snapshot itself does not")
    parser.add_argument('--release', required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error('Choose a new release output directory')
    # Reject missing distro inputs before anything is assembled.
    for name in ('base', 'base_receipt', 'splash', 'logo', 'busybox', 'dropbear', 'dropbearkey'):
        if not getattr(args, name).is_file():
            parser.error(f'Missing input file: {getattr(args, name)}')
    try:
        validate(args.architecture)
        args.orchard = snapshot.directory(args.orchard)
        document = json.loads(args.inputs.read_text()) if args.inputs else None
        # Every platform the build was for runs the root's architecture.
        for name in (document or {}).get('platforms') or ():
            if platform_arch(name, args.orchard) != args.architecture:
                raise ValueError(f'{name} is not a platform of the {args.architecture} root')
    except (ValueError, OSError) as error:
        parser.error(str(error))
    revision = (document or {}).get('orchard') or snapshot.revision(args.orchard)
    if not revision:
        parser.error(f'{args.orchard} is no git checkout and no --inputs names its revision')
    public_root = build_root(args.base, args.base_receipt, args.output, args.release,
                             tools={'dropbear': args.dropbear, 'dropbearkey': args.dropbearkey, 'busybox': args.busybox},
                             splash=args.splash, architecture=args.architecture)
    snapshot.command(args.orchard, 'orchard.image.root_image', args.output / 'rootfs.tar.zst', '--output', args.output)
    root = json.loads((args.output / 'root-image.json').read_text())
    if args.architecture == 'aarch64':   # a 32-bit release has no logo
        shutil.copyfile(args.logo, args.output / 'logo.bin')
    published = write_manifests(args.output, args.release, root, revision, architecture=args.architecture)
    # Assembly provenance is separate from the public installation contract.
    receipt = {'schema': 3, 'release': args.release, 'architecture': args.architecture, 'orchard': revision,
               'public_root': public_root,
               'inputs': {name: {'bytes': path.stat().st_size, 'sha256': sha(path)}
                          for name, path in vars(args).items() if isinstance(path, Path) and path.is_file()}}
    (args.output / 'build-receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print('Public release ready:', published)
    print('Pinned index:', args.output / 'index.toml')


if __name__ == '__main__':
    main()

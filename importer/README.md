# Import your own game files

Converts an unpacked Windows copy of *Butterfly Escape* (2006) into the asset format used by the Android engine: 3D models, paths, textures, fonts, sounds, the English butterfly texts and the credits picture. Everything comes from your own copy. Nothing is downloaded, and no copy protection is bypassed.

Wide backgrounds are made by scaling the original picture up 2.4 times and filling the sides with a blurred copy of it.

The places where balls go out of sight (gates, tunnels, plants) are taken from your copy unchanged. Scarab Bloom's own gates are not used.

> The Android engine isn't published yet, so for now the result can't be played.

## You need

- Python 3.9 or newer
- [Pillow](https://pypi.org/project/pillow/) (`pip install pillow`) or `ffmpeg`
- Your own complete copy of the game, already unpacked, with the folders `Defs`, `Objects`, `Sounds` and `Textures` and the main program file

## Run it

```sh
python3 importer/import_assets.py --input /path/to/game --output app-assets
```

If the main program isn't found, name it with `--exe`. `--help` lists the other options.

*Butterfly Escape* belongs to its owners. This tool is not affiliated with them. Please don't share the converted files.

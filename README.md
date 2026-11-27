# Getaway London map builder for BeamNG.drive

Builds a BeamNG.drive map of central London from a rip of The Getaway's (PS2) city as `big*.glb` chunks. It runs on Windows, Linux and macOS.

**No game assets are included.** This repository only holds the converter. You supply the map rip yourself, and the builder turns it into a BeamNG mod on your own machine. The resulting map is made from Sony's game assets, so build it for yourself and don't share it.

## What you need

- **Python 3.9 or newer.**
  - Windows: install from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  - macOS: install from python.org. Its installer includes tkinter, which the window needs.
  - Linux: use your distribution's Python and add tkinter: `python3-tk` (Debian/Ubuntu), `python3-tkinter` (Fedora) or `tk` (Arch).
- **Blender 4.2 or newer** from https://www.blender.org/download/. The builder runs it in the background to read and convert the meshes. It's tested with Blender 5.2.
- **The map source:** `thegetaway-world.zip`, or a folder of `big*.glb` files.
- **Optional, for HD textures:** a PCSX2 texture replacement pack for The Getaway (`SCUS-97133.zip`, the folder with `replacements/*.dds`).
- About **30 GB of free disk space** for a build with HD textures.

The AI upscaler is [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) (ncnn-vulkan build, BSD-3-Clause). On the first HD build, the builder downloads the official release for your system into `tools/realesrgan`. It needs a graphics card with Vulkan support. On a Mac, that means MoltenVK, which the release includes.

## Running it

| System | Start the builder |
|---|---|
| Windows | Double-click **`Build Getaway London.bat`** |
| macOS | Double-click **`Build Getaway London.command`**. The first time, right-click it and choose Open. |
| Linux | Run **`./build-getaway-london.sh`** |

Check the paths it found, choose your options, and press **Build map**.

| Option | What it does |
|---|---|
| HD textures | Uses the texture pack's HD version wherever a pack texture matches a map texture. Untick it for the original PS2 textures, which give a smaller, faster build. |
| AI-upscale the rest | Textures the pack doesn't cover get a 2× Real-ESRGAN upscale. |
| Collision on small props | Gives posts, bollards, bins and signs collision. It's off by default so you don't snag on every lamp post. |
| Keep the police stingers | Untick it to leave the spike strips out. |
| Keep the road-block slabs | Untick it to remove the red concrete slabs that close off roads, so those streets become drivable. |
| Remove the PS2 river backdrop | The PS2 drew cardboard-cutout skylines along the Thames for its short draw distance. This option removes them and keeps the bridges, the London Eye and County Hall. |
| Install into BeamNG | Links the built mod into `<BeamNG user folder>/mods/unpacked/getaway_london` and clears BeamNG's cache for the map. |
| Parallel jobs | How many Blender processes run at once. Each one uses about 1.5 GB of RAM. |

### Where BeamNG's user folder is

The builder looks for it automatically:

- **Windows:** `%LOCALAPPDATA%\BeamNG\BeamNG.drive\current`
- **Linux, native build:** `~/.local/share/BeamNG/BeamNG.drive/current`
- **Linux, Steam with Proton:** `<Steam>/steamapps/compatdata/284160/pfx/drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current`
- **macOS:** BeamNG doesn't run on a Mac. Untick *Install into BeamNG*, then copy `build/getaway_london` to `mods/unpacked/` in BeamNG's user folder on the PC you play on.

### Build times

Each step skips itself when its result is already up to date:

- **First build:** about an hour. Unpacking, matching the texture pack and the first conversion pass happen only once.
- **Rebuild after changing options:** 15–25 minutes.

### Logs

- `logs/builder.txt` has the builder's own messages.
- `logs/big<N>.log` has the output for each chunk.

## Command line

The window just wraps `tools/pipeline.py`, which you can also run directly. Use `python3` on Linux and macOS:

```
python tools/pipeline.py --source thegetaway-world.zip --pack SCUS-97133.zip
python tools/pipeline.py --no-hd --no-stingers --no-roadblocks --small-prop-collision
python tools/pipeline.py --help
```

## Where things go

| Folder | Contents |
|---|---|
| `source/` | The unpacked `big*.glb` chunks |
| `build/` | Everything generated: texture caches, atlases, the mod itself in `build/getaway_london` |
| `tools/` | The converter scripts. `convert_chunk.py` holds all the clean-up rules |

You can delete `build/` to start completely fresh.

## Credits

- **The map rip:** the `big*.glb` chunks come from getaway-tool by [deanwyns](https://github.com/deanwyns), which extracts The Getaway's city from the PS2 game. Thanks to Dean for the work that made this project possible.
- **Code:** written by [Claude](https://www.anthropic.com/claude), Anthropic's AI model, in Claude Code, directed and play-tested by mikeysims.
- **AI upscaling:** [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) by Xintao Wang et al. (BSD-3-Clause), downloaded at build time.
- **The Getaway** is © Sony Interactive Entertainment, developed by Team Soho. This project isn't affiliated with or endorsed by Sony or BeamNG.

## Licence

The builder's code is under the [MIT licence](LICENSE). That covers this repository's scripts only, not the game's assets or any map you build from them.

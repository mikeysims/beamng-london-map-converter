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
| Street props | What lamp posts, bollards, railings and cones do when you hit them. **Solid**: they collide like walls. **Drive through**: small props have no collision, so you don't snag on every lamp post. **Physics 1, 2, 3**: near you they become real moveable props that bend and snap off. Level 1 (the default) does bollards and cones (big street lamps stay solid, the rest drive-through). Levels 2 and 3 are experimental and can be too slow to play: level 2 adds the smaller lamp posts and railings, and level 3 adds everything, including the big street lamps. The physics levels also build a second mod, `getaway_props`, with the props on their own (look under "Getaway London" in the vehicle list). Like the map, it's built from your copy of the game and is for personal use only. |
| Keep the police stingers | Untick it to leave the spike strips out. |
| Keep the road-block slabs | Untick it to remove the red concrete slabs that close off roads, so those streets become drivable. |
| Remove the PS2 river backdrop | The PS2 drew cardboard-cutout skylines along the Thames for its short draw distance. This option removes them and keeps the bridges, the London Eye and County Hall. |
| Install into BeamNG | Links the built mod into `<BeamNG user folder>/mods/unpacked/getaway_london` and clears BeamNG's cache for the map. |
| Parallel jobs | How many Blender processes run at once. Each one uses about 1.5 GB of RAM. |

### Fixing the AI road network by hand

BeamNG's AI traffic, the minimap and navigation follow an invisible road network. The builder ships with a hand-corrected network (`tools/ai_roads_default.json`): divided roads split into two carriageways, Soho's one-way streets set, and paths through parks removed. Each road has a type (main road, street, side street or alley), which sets how much the AI prefers it and its default speed limit.

Without the shipped file, the builder traces the network automatically from the streets (carriageway only, pavements left out) and picks each road's type from its width.

You can refine the network further in the road editor:

1. Build the map once.
2. Press **Edit AI roads**. The editor opens in your web browser, on a street map of the city. Keep the builder window open while you edit.
3. Fix things up: drag points, drag the ＋ handles to add bends, draw missing roads, delete wrong ones, set one-way streets and their direction, and change road types and speed limits. The keys are listed in the editor's side panel. **Mark checked** helps you track which streets you've been through.
4. Press **Save**. It writes `ai_roads.json` in the project folder.
5. Press **Apply road edits** in the builder. It rewrites the level files in under a minute, without a full rebuild.

Tick **Road textures from above** (key T) to swap the street map for a top-down render of the map's own textures, so you can read lane markings, arrows and one-way signs. The builder's *aerial* step renders it once, in about 7 minutes.

Roads only connect where they meet end to end, so when you draw or drag onto the middle of a road, the editor splits it there to make a junction. For a bridge or an underpass, hold **Alt** while you drag or draw, so the roads cross without joining.

Roads with a central reservation work best as two one-way carriageways. The tracer does this automatically where it can tell. In the editor, **Dual carriageway** (key C) splits a selected road into two narrow one-way roads that keep left, and **Find divided roads** does it across the whole map.

Once `ai_roads.json` exists, every build uses it instead of the shipped network. If a later version ships a better network, the editor's *Start again from the shipped network* button swaps your copy for it. *Start again from the traced network* does the same with the raw trace. Undo brings yours back until you close the page. You can also run the editor on its own with `python tools/road_editor.py`.

### London traffic

With BeamNG's traffic switched on, the map makes it look like London (only on this map):

- **Black cabs** make up about 15% of the traffic and are the only taxis. BeamNG's own taxis are swapped for them, and cabs stay black.
- **Buses:** one red Routemaster or Metroline bus, or two in heavier traffic.
- **Busier streets:** with the traffic amount on Auto, you get 2.5 times the usual number of cars (up to 24). Cars that drive out of sight come back sooner and closer to you, so the streets stay busy without simulating more cars.

The cabs and buses come from vehicle mods you install yourself. Each part works with whichever of these you have, and does nothing without them:

- black cabs: *London Taxi 1996* (`www_thegy6place_london_taxi_1996`);
- Routemasters: the *Routemaster series* (`jonnycuba_aec_routemaster`);
- Metroline buses: the *Hirochi Aero* bus (`JAero_NSB`) with GBorge98's *TfL skin pack*.

To change the shares or the vehicle lists, edit `tools/mod/lua/ge/extensions/getawayLondon/traffic.lua`. The next build copies it into the map. If traffic stutters, turn on BeamNG's simplified traffic vehicles; the cabs and buses keep their full models.

### Bus routes

The map has London bus routes for BeamNG's bus mode: route 7 (Marble Arch – Holborn along Oxford Street), route 15 (Trafalgar Square – St Paul's along the Strand and Fleet Street) and route 9 (Hyde Park Corner – Parliament Square along Piccadilly and past Trafalgar Square). In freeroam they're Bus Route missions: drive to the start marker, or pick one from the missions list. Each route runs both ways.

Routes live in `tools/bus_routes.json`. Each route lists the points it drives through (`via`) and its stops (`stops`, plus `return_stops` for the way back), as world coordinates like the road editor's. The path between points follows the AI road network, so it keeps to one-way streets and the correct side of divided roads. Each stop snaps onto that path and moves into the kerb lane on the left. To get a stop every 400 m automatically, leave out `stops`. Change the bus with `vehicle` (default `citybus`). Run `python -I tools/bus_routes.py --preview` to list the stops and draw `build/bus_routes.png`, then press **Apply road edits** (or rebuild) to put the changes in the map.

### Night

At dusk BeamNG switches on the map's night lighting, and switches it off again at dawn:

- sodium-orange street lamps on the game's own lamp posts, plus extra lamps along streets that have none;
- a dim red glow at traffic signals and an amber one on Belisha beacons;
- warm light spilling from shop fronts onto the pavement;
- floodlit facades, brighter at street level and fading into the dark higher up;
- lit windows on building facades, found automatically in the textures. Each building gets its own light: amber homes and pubs, warm white, offices lit floor by floor in cool or blue-white light, or a mix;
- the London Eye floodlit: the wheel cool blue-white, the capsules warm white;
- Big Ben and the Palace of Westminster floodlit gold, with the clock faces lit;
- the Thames bridges lit in their own colours: Westminster teal under the arches, the Golden Jubilee footbridges at Hungerford cool white, Waterloo a violet line along the deck, the Blackfriars rail bridge blue and white, and London Bridge washed red to violet to blue. Their positions and colours are in `BRIDGES` in `tools/night_lights.py`;
- a deep navy night sky with a warm haze, which also dimly lights the streets between the lamps.

To change the mix of building lights, edit `MOODS` in `tools/build_glow.py`.

Two environment variables, set before a build (or before "Apply road edits"), tune the look:

- `GW_GLOW_NITS`: facade and window glow brightness (default 200);
- `GW_NIGHT_AMBIENT`: sky glow and ambient light between the lamps (default 1; try 1.5 for brighter, 0.7 for darker).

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
python tools/pipeline.py --no-hd --no-stingers --no-roadblocks --props physics1
python tools/pipeline.py --help
```

## Where things go

| Folder | Contents |
|---|---|
| `source/` | The unpacked `big*.glb` chunks |
| `build/` | Everything generated: texture caches, atlases, the mod itself in `build/getaway_london` |
| `tools/` | The converter scripts. `convert_chunk.py` holds all the clean-up rules |
| `ai_roads.json` | Your hand-edited AI road network, if you've saved one in the road editor |

You can delete `build/` to start completely fresh.

## Credits

- **The map rip:** the `big*.glb` chunks come from getaway-tool by [deanwyns](https://github.com/deanwyns), which extracts The Getaway's city from the PS2 game. Thanks to Dean for the work that made this project possible.
- **Code:** written by [Claude](https://www.anthropic.com/claude), Anthropic's AI model, in Claude Code, directed and play-tested by mikeysims.
- **AI upscaling:** [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) by Xintao Wang et al. (BSD-3-Clause), downloaded at build time.
- **The Getaway** is © Sony Interactive Entertainment, developed by Team Soho. This project isn't affiliated with or endorsed by Sony or BeamNG.

## Licence

The builder's code is under the [MIT licence](LICENSE). That covers this repository's scripts only, not the game's assets or any map you build from them.

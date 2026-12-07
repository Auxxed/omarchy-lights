# Lights (OpenRGB Controller for Linux & Omarchy)

**Unified RGB lighting for your keyboard, motherboard, GPU, and RAM on Linux — with software Direct-mode effects, localhost-only OpenRGB security, saved scenes, a standalone CLI/Waybar tool, and an Omarchy bar panel.**

Website: **https://auxxed.github.io/omarchy-lights/**

### Standalone Linux / Waybar Quick Start

```bash
git clone https://github.com/Auxxed/omarchy-lights.git
cd omarchy-lights
./bin/start-openrgb                           # start OpenRGB bound strictly to 127.0.0.1

./bin/lights-cli                              # list connected RGB device groups
./bin/lights-cli color '#38bdf8' --brightness 70 --effect breathe
./bin/lights-cli flash '#4ade80' 2            # visual notification flash
./bin/lights-cli off                          # turn all lights off
./bin/lights-cli --waybar                     # Waybar JSON status
```

---

One color for the keyboard, the motherboard, the graphics card and the memory,
or a color of its own for any of them. The four RAM sticks are one switch.
The color follows the Omarchy theme, or any color you pick, and whole setups
can be saved as scenes.

This is a personal replacement for OmaRGB on this PC. It talks to the OpenRGB
server on `127.0.0.1:6742`. Effects use each device's own firmware modes when
available. USB peripherals that only expose a per-LED Direct mode to OpenRGB
(such as the Apex 7) animate Breathe, Flash, Double flash, Chase, Cycle,
Rainbow and Random in software over Direct frames, using the keyboard's LED
matrix layout for spatial effects and idling completely when solid or off.

![Panel](preview.png)

When the server is not running the panel says so and offers **Start
OpenRGB** (`omarchy-shell lights start` does the same). It starts your own
`openrgb.service` user unit if there is one, else a detached server bound to
`127.0.0.1` only: OpenRGB's SDK takes commands from anyone who can reach the
port, so it is never opened wider. Without OpenRGB installed the button
becomes **Install OpenRGB…**, which opens a terminal running
`omarchy-pkg-add openrgb`; the password prompt, if any, is yours. Nothing
starts on its own.

## Using it

- **Bar icon:** left click opens the panel, right click turns the lights off
  and on, the scroll wheel sets the brightness in 5% steps. The icon wears the
  color the hardware is showing.
- **Panel:** the first chip (a palette mark) follows the theme accent. The other
  chips are fixed colors. The two strips pick any hue and how saturated it is.
  The slider sets the brightness. Each device row shows the color it is set
  to, and clicking a row turns that device on or off. The header names the
  color (Green, Theme accent, Custom color) rather than printing its hex.
- **Effects:** Solid, Breathe, Flash, Double flash, Chase, Cycle, Rainbow and
  Random. Only effects that some lit device can do are offered. A device
  without the chosen effect uses a close stand-in (the card and the board have
  no Rainbow, so they cycle) or stays solid, and its row says so. Cycle,
  Rainbow and Random bring their own colors, so the color controls fade while
  one is picked. The speed slider appears while anything moves.
- **Own colors and effects:** click a device's color dot. The chips, strips
  and effect buttons then set that device only, and the header says which
  one. The link chip and the Shared effect put it back on the shared color
  and effect. Click the dot again, press Done or Esc to go
  back. A small second dot appears on a device only when the hardware
  reports a different color from the one set (it hasn't taken it yet).
- **Scenes:** a scene saves the color (or theme follow), brightness, effect
  and speed, which devices are lit, and their own colors and effects. Click one to apply it; the one
  the lights match is highlighted. `+` saves the current lights under a name,
  and saving under an existing name replaces it. Right click deletes. Night
  and Everything are there until you save or delete your first scene.
- **Keys in the panel:** `o` power, `t` theme follow, `e` next effect (`E`
  back), `,` and `.` slower and faster,
  `[` and `]` hue, left and right brightness (also `-` and `=`), `j`/`k` or
  up/down to move between devices, Enter to switch the highlighted one, `c` to
  give the highlighted one its own color, `s` to save a scene, `1`–`9` to
  apply one. Each control's tooltip names its key; the row highlight only
  appears once you move with the keys.

Dragging a strip or the slider changes the hardware live. The setting is
written to `shell.json` once you let go.

## It keeps the color on

The bridge watches the OpenRGB connection all the time, not only when it sends
something, and puts the last color back by itself when:

- OpenRGB restarts or starts after the shell,
- OpenRGB reports a changed device list (the keyboard plugged back in),
- the machine wakes from suspend, when the RAM and the board have often
  forgotten their color.

## Commands

```bash
omarchy-shell lights toggle          # open or close the panel
omarchy-shell lights lights          # power on or off
omarchy-shell lights start           # start the OpenRGB server if it is down
omarchy-shell lights on
omarchy-shell lights off
omarchy-shell lights color ff8800    # a fixed color, stops following the theme
omarchy-shell lights theme           # follow the theme again
omarchy-shell lights brightness 40
omarchy-shell lights flash ff6a1a 3           # pulse 3 times (1-5), then back as it was
omarchy-shell lights deviceColor gpu 00ff00   # gpu gets its own color
omarchy-shell lights deviceColor gpu reset    # back to the shared color
omarchy-shell lights resetColors              # every device back to shared
omarchy-shell lights effect rainbow           # shared effect
omarchy-shell lights deviceEffect gpu breathe # the card breathes on its own
omarchy-shell lights deviceEffect gpu reset
omarchy-shell lights resetEffects
omarchy-shell lights speed 70                 # 0 slowest, 100 fastest
omarchy-shell lights effects                  # JSON: what each device can do
omarchy-shell lights scene Night              # apply a scene (any case)
omarchy-shell lights saveScene "Movie"        # save the current lights
omarchy-shell lights deleteScene Movie
omarchy-shell lights scenes                   # JSON list of names
omarchy-shell lights status          # JSON: on, color, brightness, scene, ...
```

Effect names are `solid`, `breathe`, `flash`, `doubleflash`, `chase`,
`cycle`, `rainbow` and `random`. Device names for `deviceColor` and
`deviceEffect` are `keyboard`, `board`, `gpu`, `memory`,
`cooler`, `strips`, `mouse` and `headset`.

The `flash` command (not the Flash effect) is for other programs, such as
QuickPuff when the Peak is ready. Every lit device shows the color for about
0.4 s and what it was showing for 0.3 s, that many times, at the current
brightness; then the lights are exactly as before, firmware effects and
speed included. It saves nothing, so a shell restart mid-flash comes back
on your own lights. It answers `ok`, `lights are off` (and does nothing),
`not connected` or `invalid color`. A second flash starts the pulse over
and still ends on your lights, and any change to the lights ends a flash.

These work well as Hyprland bindings, for example
`bind = SUPER ALT, L, exec, omarchy-shell lights lights`.

## Hardware notes

The motherboard and the memory use Static for a solid color. Direct on this
board can disagree with Static about red and green. The graphics card and the
keyboard use Direct, which is the solid mode they actually have; when an effect
is chosen and a USB peripheral has no firmware mode for it, the bridge streams
Direct frames at up to 25 fps (skipping unchanged frames) and reads the zone's
LED matrix so Rainbow and Chase sweep horizontally across the keys. A mode is
only written when it would change, so dragging a strip does not make the RAM
flicker or restart a running effect. Speed is mapped from each mode's slowest
to its fastest; the RAM and the board count that range backwards. Effects
that bring their own colors are dimmed through the mode's own brightness
where the device has one (the board and the card's Spectrum Cycle) or directly
in the software frames on the keyboard; the RAM effects of that kind run at
full brightness.

While a lighting header still reports zero LEDs, the plugin sets D_LED1 to 29
and D_LED2 to 32 on the Z590 AORUS PRO AX. A header that already has a length
is left alone. Override either number with `zoneSizes` on this widget's entry
in `~/.config/omarchy/shell.json`.

## Tests

```bash
python3 -I tests/test_lights.py     # the bridge, against a fake OpenRGB server
python3 -I tests/test_hardening.py  # plain-text QML, argv-only processes
node tests/test_model.js            # scenes, per-device colors, flash
```

None of them touch the real OpenRGB server. CI runs all three.

## Removing

```bash
omarchy plugin disable auxxed.lights
omarchy plugin remove auxxed.lights
```

Removal drops the widget and its entry in `~/.config/omarchy/shell.json`.
That entry is the only place the plugin stores anything: whether the lights
are on, which groups are included, the last chosen color, the brightness,
each device's own color and the scenes.
OpenRGB and its own settings stay installed.

## License

MIT. OpenRGB itself is GPL-2.0. This plugin only speaks its local SDK.

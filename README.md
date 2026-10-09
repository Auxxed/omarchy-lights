# Lights

One color for the keyboard, the motherboard, the graphics card and the memory.
The four RAM sticks are one switch. The color follows the Omarchy theme, or
any color you pick.

This is a personal replacement for OmaRGB on this PC. It talks to the OpenRGB
server that is already running on `127.0.0.1:6742`. It does not install
packages, start that server, or animate the keyboard in software. The Apex 7
only exposes a solid color to OpenRGB, so breathing is sent only to devices
whose own firmware has that mode.

## Using it

- **Bar icon:** left click opens the panel, right click turns the lights off
  and on, the scroll wheel sets the brightness in 5% steps. The icon wears the
  color the hardware is showing.
- **Panel:** the first chip (marked A) follows the theme accent. The other
  chips are fixed colors. The two strips pick any hue and how saturated it is.
  The slider sets the brightness. Each device row shows the color the
  controller reports, and clicking a row turns that device on or off.
- **Keys in the panel:** `o` power, `t` theme follow, `b` solid or breathe,
  `[` and `]` hue, left and right brightness (also `-` and `=`), `j`/`k` or
  up/down to move between devices, Enter to switch the highlighted one.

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
omarchy-shell lights on
omarchy-shell lights off
omarchy-shell lights color ff8800    # a fixed color, stops following the theme
omarchy-shell lights theme           # follow the theme again
omarchy-shell lights brightness 40
omarchy-shell lights status          # JSON: on, color, brightness, ...
```

These work well as Hyprland bindings, for example
`bind = SUPER ALT, L, exec, omarchy-shell lights lights`.

## Hardware notes

The motherboard and the memory use Static for a solid color. Direct on this
board can disagree with Static about red and green. The graphics card and the
keyboard use Direct, which is the solid mode they actually have. A mode that
is already active is not written again, only its LED colors, so dragging a
strip does not make the RAM flicker.

While a lighting header still reports zero LEDs, the plugin sets D_LED1 to 29
and D_LED2 to 32 on the Z590 AORUS PRO AX. A header that already has a length
is left alone. Override either number with `zoneSizes` on this widget's entry
in `~/.config/omarchy/shell.json`.

## Tests

```bash
python3 -I tests/test_lights.py
```

They use a fake OpenRGB server and never touch the real one.

## Removing

```bash
omarchy plugin disable auxxed.lights
omarchy plugin remove auxxed.lights
```

Removal drops the widget and its entry in `~/.config/omarchy/shell.json`.
That entry is the only place the plugin stores anything: whether the lights
are on, which groups are included, the last chosen color and the brightness.
OpenRGB and its own settings stay installed.

## License

MIT. OpenRGB itself is GPL-2.0. This plugin only speaks its local SDK.

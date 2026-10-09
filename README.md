# Lights

One color for the keyboard, the motherboard, the graphics card and the memory.
The four RAM sticks are one switch. The color follows the Omarchy theme.

This is a personal replacement for OmaRGB on this PC. It talks to the OpenRGB
server that is already running on `127.0.0.1:6742`. It does not install
packages, start that server, or animate the keyboard in software. The Apex 7
only exposes a solid color to OpenRGB, so breathing is sent only to devices
whose own firmware has that mode.

Left click the bulb to open the panel. Right click turns the included devices
off. `o` toggles power, `t` toggles theme follow, `b` toggles solid and
breathe, `j` and `k` move between devices, Enter toggles the highlighted one.

```bash
omarchy-shell lights toggle
omarchy-shell lights lights
```

The motherboard and the memory use Static for a solid color. Direct on this
board can disagree with Static about red and green. The graphics card and the
keyboard use Direct, which is the solid mode they actually have.

While a lighting header still reports zero LEDs, the plugin sets D_LED1 to 29
and D_LED2 to 32 on the Z590 AORUS PRO AX. A header that already has a length
is left alone. Override either number with `zoneSizes` on this widget's entry
in `~/.config/omarchy/shell.json`.

## Removing

```bash
omarchy plugin disable auxxed.lights
omarchy plugin remove auxxed.lights
```

Removal drops the widget and its entry in `~/.config/omarchy/shell.json`.
That entry is the only place the plugin stores anything: whether the lights
are on, which groups are included, and the last chosen color. OpenRGB and its
own settings stay installed.

## License

MIT. OpenRGB itself is GPL-2.0. This plugin only speaks its local SDK.

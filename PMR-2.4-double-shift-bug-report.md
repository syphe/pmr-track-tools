# PMR 2.4.0.0 intermittently shifts twice from one paddle or sequential-shifter press

One shift input occasionally moves the car two gears. I first noticed this after updating to 2.4.0.0. I reproduced it with both the sequential shifter and the wheel paddles, including with the sequential-shifter bindings removed. During a confirmed **4th-to-2nd paddle downshift**, the Windows HID report showed one continuous button press while PMR’s input binding registered two presses.

## Environment

- Project Motor Racing 2.4.0.0, build `b34834`, Steam PC
- Windows 11 Pro 25H2, x64, OS build `26200.9974`
- MOZA R12 wheelbase, USB VID/PID `346E:0006`. PMR listed both the paddles and the observed sequential-shifter binding under the R12.
- Tested on 1 December 2026. The previous locally logged PMR version was 2.3.0.3 (`b34510`). The onset after updating is based on play experience. The paired traces below were recorded on 2.4.0.0.

## How to reproduce

1. With the MOZA R12 connected, bind the wheel paddles to **Gear Up** and **Gear Down**. Remove the sequential-shifter bindings to isolate the paddles.
2. Drive a car with manual shifting and get into 4th gear.
3. Tap the downshift paddle once and watch the gear indicator. Repeat with separate taps as needed. The issue is intermittent.

**Expected.** One press moves the car from 4th to 3rd.

**Observed.** One press moved the car from 4th to 2nd. I also observed a paddle upshift from 4th to 6th after unbinding the sequential shifter, and a sequential-shifter upshift from 3rd to 5th in the original test.

## Paired Windows and PMR traces

I recorded the R12’s Windows HID input reports while tracing input-binding edges in the live GIANTS Lua debugger. Windows saw the downshift paddle as HID Button Page usage `13`. PMR mapped it to `VEHICLE_SHIFT_GEAR_DOWN` on `BUTTON_7` in the `VEHICLE` input context.

In two matched downshifts, the HID reports showed one continuous press. PMR recorded a release about 120 ms into the press and a second press on the next game frame, about 5.5 ms later. The second example is the confirmed 4th-to-2nd jump.

Times are milliseconds relative to the initial press in each trace. The Windows reader and game debugger used independent clocks. Events were matched by input order and timing.

| Downshift | Windows HID button transitions | PMR input-binding transitions |
| --- | --- | --- |
| Earlier occurrence | Press `0.0`, release `189.6` | Press `0.0`, release `119.0`, press `124.5`, release `184.0` |
| **4th to 2nd** | Press `0.0`, release `192.0` | Press `0.0`, release `120.0`, press `125.5`, release `192.4` |

The Windows capture read 88,395 HID reports with zero parser errors across the test session. The temporary Lua trace sampled the binding flags once per frame and removed itself when the game returned to the pause menu.

## Earlier sequential-shifter trace

During the 3rd-to-5th upshift, PMR recorded two press edges from the same `VEHICLE_SHIFT_GEAR_UP` binding, `UNMAPPED_BUTTON_113` on the R12. The binding registered a release `9.2 ms` after the first press, followed by a second press at `16.9 ms`. The other upshift bindings stayed idle during that event. This earlier test used the game debugger alone.

## Where to look

The paired downshift traces place the extra transition between the Windows HID report stream and PMR’s input-binding state. The repeatable release roughly 120 ms into a continuously held input may help narrow down the input polling or binding logic involved. The exact source of the extra transition is still unverified.

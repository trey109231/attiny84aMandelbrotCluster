#!/usr/bin/env python3
"""
AD3 multi-worker Mandelbrot host for ATtiny84A render cluster.

Protocol expected by each ATtiny worker:
  0xA0           -> ping, next byte returns 0x5A
  0xB1 row       -> compute row
  0xB2 + dummies -> read WIDTH ASCII bytes

Shared runtime wiring:
  AD3 DIO0 -> all workers PA4/SCK   / pin 9
  AD3 DIO1 -> all workers PA6/MOSI  / pin 7
  AD3 DIO2 <- all workers PA5/MISO  / pin 8
  AD3 V+   -> all workers VCC       / pin 1, when --target-power is used
  AD3 GND  -> all workers GND       / pin 14

Individual chip-select wiring:
  Worker 0: AD3 DIO3 -> PA7/CS / pin 6
  Worker 1: AD3 DIO5 -> PA7/CS / pin 6
  Worker 2: AD3 DIO6 -> PA7/CS / pin 6
  Worker 3: AD3 DIO7 -> PA7/CS / pin 6
  Worker 4: AD3 DIO8 -> PA7/CS / pin 6

Example:
  python ad3_mandel_host_multi.py --target-power --vplus 3.3 --cs-pins 3,5,6,7,8 --rows 40 --width 80 --out mandel_multi.txt
"""

import argparse
import ctypes
import os
import platform
import sys
import time
from ctypes import byref, c_bool, c_double, c_int, c_uint


# ------------------------------------------------------------
# WaveForms / DWF loading
# ------------------------------------------------------------

def load_dwf():
    system = platform.system()

    if system == "Windows":
        try:
            return ctypes.cdll.dwf
        except Exception:
            return ctypes.cdll.LoadLibrary("dwf.dll")

    if system == "Darwin":
        candidates = [
            "/Library/Frameworks/dwf.framework/dwf",
            "/Applications/WaveForms.app/Contents/Frameworks/dwf.framework/dwf",
        ]
        for path in candidates:
            if os.path.exists(path):
                return ctypes.cdll.LoadLibrary(path)
        return ctypes.cdll.LoadLibrary("libdwf.dylib")

    return ctypes.cdll.LoadLibrary("libdwf.so")


dwf = load_dwf()


def setup_dwf_prototypes():
    # Error reporting
    dwf.FDwfGetLastErrorMsg.argtypes = [ctypes.c_char_p]
    dwf.FDwfGetLastErrorMsg.restype = None

    # Device
    dwf.FDwfDeviceOpen.argtypes = [c_int, ctypes.POINTER(c_int)]
    dwf.FDwfDeviceOpen.restype = c_bool

    dwf.FDwfDeviceClose.argtypes = [c_int]
    dwf.FDwfDeviceClose.restype = None

    try:
        dwf.FDwfDeviceAutoConfigureSet.argtypes = [c_int, c_int]
        dwf.FDwfDeviceAutoConfigureSet.restype = c_bool
    except AttributeError:
        pass

    # DigitalIO output
    dwf.FDwfDigitalIOOutputEnableSet.argtypes = [c_int, c_uint]
    dwf.FDwfDigitalIOOutputEnableSet.restype = c_bool

    dwf.FDwfDigitalIOOutputSet.argtypes = [c_int, c_uint]
    dwf.FDwfDigitalIOOutputSet.restype = c_bool

    dwf.FDwfDigitalIOConfigure.argtypes = [c_int]
    dwf.FDwfDigitalIOConfigure.restype = c_bool

    # DigitalIO input, same style as your working flasher
    dwf.FDwfDigitalIOStatus.argtypes = [c_int]
    dwf.FDwfDigitalIOStatus.restype = c_bool

    dwf.FDwfDigitalIOInputStatus.argtypes = [c_int, ctypes.POINTER(c_uint)]
    dwf.FDwfDigitalIOInputStatus.restype = c_bool

    try:
        dwf.FDwfDigitalOutReset.argtypes = [c_int]
        dwf.FDwfDigitalOutReset.restype = c_bool
    except AttributeError:
        pass

    try:
        dwf.FDwfDigitalInReset.argtypes = [c_int]
        dwf.FDwfDigitalInReset.restype = c_bool
    except AttributeError:
        pass

    # AnalogIO / AD3 supplies
    dwf.FDwfAnalogIOEnableSet.argtypes = [c_int, c_int]
    dwf.FDwfAnalogIOEnableSet.restype = c_bool

    dwf.FDwfAnalogIOConfigure.argtypes = [c_int]
    dwf.FDwfAnalogIOConfigure.restype = c_bool

    dwf.FDwfAnalogIOChannelNodeSet.argtypes = [c_int, c_int, c_int, c_double]
    dwf.FDwfAnalogIOChannelNodeSet.restype = c_bool


setup_dwf_prototypes()


def dwf_error(prefix="DWF error"):
    buf = ctypes.create_string_buffer(512)
    try:
        dwf.FDwfGetLastErrorMsg(buf)
        return f"{prefix}: {buf.value.decode(errors='replace')}"
    except Exception:
        return f"{prefix}: unknown DWF error"


def check(ok, label):
    if not ok:
        raise RuntimeError(dwf_error(label))


# ------------------------------------------------------------
# AD3 supply helpers
# ------------------------------------------------------------

def enable_ad3_target_power(hdwf, vplus=3.3, enable_vminus=False, vminus=-3.3):
    print(f"Enabling AD3 target power: V+ = {vplus:.3f} V")
    print("V- disabled" if not enable_vminus else f"V- = {vminus:.3f} V")

    check(dwf.FDwfAnalogIOEnableSet(hdwf, c_int(0)), "Failed to disable AnalogIO master")
    check(dwf.FDwfAnalogIOConfigure(hdwf), "Failed to commit AnalogIO disable")
    time.sleep(0.1)

    # Channel 0 = V+
    check(
        dwf.FDwfAnalogIOChannelNodeSet(hdwf, c_int(0), c_int(0), c_double(1.0)),
        "Failed to enable V+ channel",
    )
    check(
        dwf.FDwfAnalogIOChannelNodeSet(hdwf, c_int(0), c_int(1), c_double(vplus)),
        "Failed to set V+ voltage",
    )

    # Channel 1 = V-
    check(
        dwf.FDwfAnalogIOChannelNodeSet(
            hdwf,
            c_int(1),
            c_int(0),
            c_double(1.0 if enable_vminus else 0.0),
        ),
        "Failed to enable/disable V- channel",
    )

    if enable_vminus:
        check(
            dwf.FDwfAnalogIOChannelNodeSet(hdwf, c_int(1), c_int(1), c_double(vminus)),
            "Failed to set V- voltage",
        )

    check(dwf.FDwfAnalogIOEnableSet(hdwf, c_int(1)), "Failed to enable AnalogIO master")
    check(dwf.FDwfAnalogIOConfigure(hdwf), "Failed to commit AnalogIO settings")

    time.sleep(0.75)
    print("AD3 target power enabled.")


def disable_ad3_target_power(hdwf):
    try:
        dwf.FDwfAnalogIOEnableSet(hdwf, c_int(0))
        dwf.FDwfAnalogIOConfigure(hdwf)
        time.sleep(0.1)
        print("AD3 target power disabled.")
    except Exception as exc:
        print(f"Warning: could not disable AD3 target power cleanly: {exc}")


# ------------------------------------------------------------
# AD3 multi-CS SPI-ish host
# ------------------------------------------------------------

class AD3MultiMandelHost:
    CMD_PING = 0xA0
    CMD_RENDER = 0xB1
    CMD_READ = 0xB2

    def __init__(
        self,
        dio_sck=0,
        dio_mosi=1,
        dio_miso=2,
        cs_pins=None,
        bit_delay_us=200.0,
        device_index=-1,
        target_power=False,
        vplus=3.3,
    ):
        if cs_pins is None:
            cs_pins = [3, 5, 6, 7, 8]

        self.dio_sck = int(dio_sck)
        self.dio_mosi = int(dio_mosi)
        self.dio_miso = int(dio_miso)
        self.cs_pins = [int(p) for p in cs_pins]
        self.bit_delay = float(bit_delay_us) / 1_000_000.0
        self.hdwf = c_int()
        self.target_power = bool(target_power)

        check(
            dwf.FDwfDeviceOpen(c_int(device_index), byref(self.hdwf)),
            "Failed to open AD3 / WaveForms device",
        )

        if self.hdwf.value == 0:
            raise RuntimeError("No WaveForms device opened.")

        try:
            dwf.FDwfDeviceAutoConfigureSet(self.hdwf, c_int(0))
        except Exception:
            pass

        try:
            dwf.FDwfDigitalOutReset(self.hdwf)
            dwf.FDwfDigitalInReset(self.hdwf)
        except Exception:
            pass

        if self.target_power:
            enable_ad3_target_power(self.hdwf, vplus=vplus, enable_vminus=False)

        self.sck_mask = 1 << self.dio_sck
        self.mosi_mask = 1 << self.dio_mosi
        self.miso_mask = 1 << self.dio_miso
        self.cs_masks = {pin: (1 << pin) for pin in self.cs_pins}

        # Host drives SCK, MOSI, and every CS. MISO is input.
        self.all_cs_mask = 0
        for mask in self.cs_masks.values():
            self.all_cs_mask |= mask

        self.output_enable_mask = self.sck_mask | self.mosi_mask | self.all_cs_mask

        # Idle: all CS high, SCK low, MOSI low.
        self.out_value = self.all_cs_mask

        check(
            dwf.FDwfDigitalIOOutputEnableSet(self.hdwf, c_uint(self.output_enable_mask)),
            "Failed to set DIO output enables",
        )
        self._write_outputs()
        time.sleep(0.05)

    def close(self):
        if self.hdwf and self.hdwf.value:
            try:
                self.all_cs_high()
                self.sck_low()
                self.mosi_low()

                # Leave all pins high-Z on exit.
                dwf.FDwfDigitalIOOutputEnableSet(self.hdwf, c_uint(0))
                dwf.FDwfDigitalIOConfigure(self.hdwf)
            except Exception:
                pass

            if getattr(self, "target_power", False):
                disable_ad3_target_power(self.hdwf)

            dwf.FDwfDeviceClose(self.hdwf)
            self.hdwf = c_int()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _write_outputs(self):
        check(
            dwf.FDwfDigitalIOOutputSet(self.hdwf, c_uint(self.out_value)),
            "Failed to write DIO outputs",
        )
        check(
            dwf.FDwfDigitalIOConfigure(self.hdwf),
            "Failed to commit DIO outputs",
        )

    def _set_bit(self, mask, high):
        if high:
            self.out_value |= mask
        else:
            self.out_value &= ~mask
        self._write_outputs()

    def sck_high(self):
        self._set_bit(self.sck_mask, True)

    def sck_low(self):
        self._set_bit(self.sck_mask, False)

    def mosi_high(self):
        self._set_bit(self.mosi_mask, True)

    def mosi_low(self):
        self._set_bit(self.mosi_mask, False)

    def all_cs_high(self):
        self.out_value |= self.all_cs_mask
        self._write_outputs()

    def cs_high(self, cs_pin):
        self._set_bit(self.cs_masks[cs_pin], True)

    def cs_low(self, cs_pin):
        # Force all others high first, then select only one worker.
        self.out_value |= self.all_cs_mask
        self.out_value &= ~self.cs_masks[cs_pin]
        self._write_outputs()

    def read_inputs(self):
        check(dwf.FDwfDigitalIOStatus(self.hdwf), "Failed to update DIO status")

        value = c_uint()
        check(
            dwf.FDwfDigitalIOInputStatus(self.hdwf, byref(value)),
            "Failed to read DIO inputs",
        )
        return int(value.value)

    def miso_is_high(self):
        return bool(self.read_inputs() & self.miso_mask)

    def transfer_byte(self, out_byte):
        in_byte = 0
        out_byte &= 0xFF

        for bit in range(7, -1, -1):
            self.sck_low()

            if out_byte & (1 << bit):
                self.mosi_high()
            else:
                self.mosi_low()

            time.sleep(self.bit_delay)

            self.sck_high()
            time.sleep(self.bit_delay)

            if self.miso_is_high():
                in_byte |= (1 << bit)

            self.sck_low()
            time.sleep(self.bit_delay)

        return in_byte

    def transaction(self, cs_pin, tx_bytes, rx_count=0):
        if cs_pin not in self.cs_masks:
            raise ValueError(f"Unknown CS pin DIO{cs_pin}")

        received = []

        self.sck_low()
        self.mosi_low()
        self.cs_low(cs_pin)
        time.sleep(self.bit_delay * 5)

        try:
            for b in tx_bytes:
                received.append(self.transfer_byte(b & 0xFF))

            for _ in range(rx_count):
                received.append(self.transfer_byte(0x00))
        finally:
            self.sck_low()
            self.mosi_low()
            time.sleep(self.bit_delay * 2)
            self.cs_high(cs_pin)
            time.sleep(self.bit_delay * 10)

        return received

    def ping(self, cs_pin):
        rx = self.transaction(cs_pin, [self.CMD_PING, 0x00])
        return rx[-1]

    def is_ready(self, cs_pin):
        try:
            return self.ping(cs_pin) == 0x5A
        except RuntimeError:
            return False

    def render_row(self, cs_pin, row):
        self.transaction(cs_pin, [self.CMD_RENDER, row & 0xFF])

    def read_row(self, cs_pin, width):
        rx = self.transaction(cs_pin, [self.CMD_READ], rx_count=width)
        return bytes(rx[-width:])


# ------------------------------------------------------------
# Scheduler
# ------------------------------------------------------------

def sanitize_ascii_row(row_bytes):
    chars = []
    for b in row_bytes:
        chars.append(chr(b) if 32 <= b <= 126 else "?")
    return "".join(chars)


def parse_cs_pins(text):
    pins = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        pins.append(int(part))
    if not pins:
        raise ValueError("No CS pins supplied")
    return pins


def main():
    parser = argparse.ArgumentParser(description="AD3 multi-worker Mandelbrot host.")

    parser.add_argument("--width", type=int, default=80, help="row width in bytes/chars")
    parser.add_argument("--rows", type=int, default=40, help="number of rows to render")
    parser.add_argument("--bit-delay-us", type=float, default=1000.0, help="bit delay in microseconds")
    parser.add_argument("--poll-s", type=float, default=0.05, help="scheduler poll interval")
    parser.add_argument("--ready-timeout", type=float, default=60.0, help="warning timeout per assigned row")
    parser.add_argument("--out", type=str, default=None, help="optional output text file")
    parser.add_argument("--ping-only", action="store_true", help="only ping all workers and exit")
    parser.add_argument("--quiet", action="store_true", help="less scheduler logging")

    parser.add_argument("--sck", type=int, default=0, help="AD3 DIO pin for shared SCK")
    parser.add_argument("--mosi", type=int, default=1, help="AD3 DIO pin for shared MOSI")
    parser.add_argument("--miso", type=int, default=2, help="AD3 DIO pin for shared MISO")
    parser.add_argument("--cs-pins", type=str, default="3,5,6,7,8", help="comma-separated CS pins")

    parser.add_argument("--target-power", action="store_true", help="enable AD3 V+ target power")
    parser.add_argument("--vplus", type=float, default=3.3, help="AD3 V+ voltage")

    args = parser.parse_args()

    if args.width <= 0:
        raise ValueError("--width must be positive")
    if args.rows <= 0:
        raise ValueError("--rows must be positive")
    if args.bit_delay_us <= 0:
        raise ValueError("--bit-delay-us must be positive")
    if args.poll_s <= 0:
        raise ValueError("--poll-s must be positive")

    cs_pins = parse_cs_pins(args.cs_pins)

    all_pins = [args.sck, args.mosi, args.miso] + cs_pins
    if any(pin < 0 or pin > 15 for pin in all_pins):
        raise ValueError("DIO pins must be in range 0..15")
    if len(set(all_pins)) != len(all_pins):
        raise ValueError(f"DIO pin mapping has duplicates: {all_pins}")

    print("Opening AD3 multi-worker host...")
    print(f"Shared pins: SCK=DIO{args.sck}, MOSI=DIO{args.mosi}, MISO=DIO{args.miso}")
    print(f"Worker CS pins: {', '.join('DIO' + str(p) for p in cs_pins)}")
    print(f"Bit delay: {args.bit_delay_us} us")
    print(f"Target power: {'enabled' if args.target_power else 'not enabled'}")

    lines = ["!" * args.width for _ in range(args.rows)]

    workers = [
        {
            "id": i,
            "cs": cs_pin,
            "busy": False,
            "row": None,
            "assigned_at": None,
            "warned_timeout": False,
            "done_rows": 0,
        }
        for i, cs_pin in enumerate(cs_pins)
    ]

    next_row = 0
    completed = 0
    start_time = time.time()

    with AD3MultiMandelHost(
        dio_sck=args.sck,
        dio_mosi=args.mosi,
        dio_miso=args.miso,
        cs_pins=cs_pins,
        bit_delay_us=args.bit_delay_us,
        target_power=args.target_power,
        vplus=args.vplus,
    ) as host:

        print()
        print("Pinging workers...")
        alive_count = 0

        for w in workers:
            resp = host.ping(w["cs"])
            ok = resp == 0x5A
            alive_count += 1 if ok else 0
            print(f"  worker {w['id']} on DIO{w['cs']}: 0x{resp:02X} {'OK' if ok else 'BAD'}")

        if alive_count == 0:
            print("No workers responded. Exiting.")
            sys.exit(1)

        if args.ping_only:
            print(f"Ping-only complete: {alive_count}/{len(workers)} workers alive.")
            return

        # Only schedule workers that answered ping.
        active_workers = [w for w in workers if host.is_ready(w["cs"])]

        if not active_workers:
            print("No workers ready after initial ping. Exiting.")
            sys.exit(1)

        print()
        print(f"Rendering {args.rows} rows × {args.width} chars using {len(active_workers)} workers...")
        print()

        # Initial fill: give one row to each worker.
        for w in active_workers:
            if next_row >= args.rows:
                break

            row = next_row
            next_row += 1

            host.render_row(w["cs"], row)
            w["busy"] = True
            w["row"] = row
            w["assigned_at"] = time.time()
            w["warned_timeout"] = False

            if not args.quiet:
                print(f"assign row {row:02d} -> worker {w['id']} DIO{w['cs']}")

        # Main scheduler loop.
        while completed < args.rows:
            made_progress = False
            now = time.time()

            for w in active_workers:
                if not w["busy"]:
                    continue

                row = w["row"]

                if (not w["warned_timeout"]) and (now - w["assigned_at"] > args.ready_timeout):
                    print(
                        f"warning: worker {w['id']} DIO{w['cs']} row {row:02d} "
                        f"has been busy for {now - w['assigned_at']:.1f}s"
                    )
                    w["warned_timeout"] = True

                # Busy workers ignore pings. Ready workers answer 0x5A.
                if not host.is_ready(w["cs"]):
                    continue

                row_bytes = host.read_row(w["cs"], args.width)
                line = sanitize_ascii_row(row_bytes)
                lines[row] = line

                completed += 1
                w["done_rows"] += 1
                made_progress = True

                elapsed = time.time() - start_time
                print(
                    f"done row {row:02d} <- worker {w['id']} DIO{w['cs']} "
                    f"({completed}/{args.rows}, {elapsed:.1f}s)"
                )
                print(line)

                # Assign next row to same worker, if any remain.
                if next_row < args.rows:
                    new_row = next_row
                    next_row += 1

                    host.render_row(w["cs"], new_row)
                    w["busy"] = True
                    w["row"] = new_row
                    w["assigned_at"] = time.time()
                    w["warned_timeout"] = False

                    if not args.quiet:
                        print(f"assign row {new_row:02d} -> worker {w['id']} DIO{w['cs']}")
                else:
                    w["busy"] = False
                    w["row"] = None
                    w["assigned_at"] = None
                    w["warned_timeout"] = False

            if not made_progress:
                time.sleep(args.poll_s)

    total_time = time.time() - start_time

    print()
    print("Final render:")
    print()
    for line in lines:
        print(line)

    print()
    print(f"Completed {args.rows} rows in {total_time:.2f}s using {len(active_workers)} workers.")
    for w in active_workers:
        print(f"  worker {w['id']} DIO{w['cs']}: {w['done_rows']} rows")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            for line in lines:
                f.write(line + "\n")

        print()
        print(f"Saved ASCII render to {args.out}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted.")
        sys.exit(130)
    except Exception as exc:
        print(f"\nERROR: {exc}")
        sys.exit(1)
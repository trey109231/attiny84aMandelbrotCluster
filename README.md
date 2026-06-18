# Tiny AVR Mandelbrot Cluster

A small distributed Mandelbrot renderer built from five ATtiny84A microcontrollers, a Digilent Analog Discovery 3, and a Python host script.

This project started as a fun way to test the idea of using very small microcontrollers as worker nodes. Each ATtiny84A runs the same firmware and computes one row of an ASCII Mandelbrot image when assigned a job. The PC-side Python host talks to all five chips over a shared SPI-style bus, assigns rows dynamically, reads the completed rows back, and reconstructs the final image.

It is not fast, but that is not really the point. The interesting part is the full stack: programming the chips, building a small multi-node bus, writing worker firmware, handling shared MISO behavior, and scheduling distributed work from the host.

## What it does

The system renders a small 80×40 Mandelbrot image as ASCII text.

The host sends row jobs to the ATtiny workers. Each worker computes the Mandelbrot escape result for that row using fixed-point math, stores the row in a small buffer, and returns the ASCII row when the host reads it back.

The host dynamically assigns new rows to whichever worker finishes first. This matters because not all Mandelbrot rows take the same amount of time to compute. Rows near the boundary of the set are more expensive, so the workers naturally finish at different times.

## Hardware

Main parts used:

* 5× ATtiny84A microcontrollers
* Digilent Analog Discovery 3
* Breadboard and jumper wires
* 0.1 µF decoupling capacitors
* 10 kΩ reset pullups
* Optional 10 kΩ pullups on chip-select lines
* Optional weak pulldown on shared MISO

The Analog Discovery 3 is used both as the runtime controller and, through a separate project, as the AVR ISP programmer.

## Wiring

All workers share the same SCK, MOSI, and MISO lines. Each worker gets its own chip-select line.

### Shared lines

```text
AD3 DIO0 -> PA4 / pin 9  SCK   on every ATtiny84A
AD3 DIO1 -> PA6 / pin 7  MOSI  on every ATtiny84A
AD3 DIO2 <- PA5 / pin 8  MISO  from every ATtiny84A

AD3 V+   -> pin 1        VCC   on every ATtiny84A
AD3 GND  -> pin 14       GND   on every ATtiny84A
```

### Individual chip-select lines

```text
Worker 0: AD3 DIO3 -> PA7 / pin 6 CS
Worker 1: AD3 DIO5 -> PA7 / pin 6 CS
Worker 2: AD3 DIO6 -> PA7 / pin 6 CS
Worker 3: AD3 DIO7 -> PA7 / pin 6 CS
Worker 4: AD3 DIO8 -> PA7 / pin 6 CS
```

### Reset

Each ATtiny84A reset pin is held high with a pullup:

```text
RESET / pin 4 -> 10 kΩ -> VCC
```

For flashing, I used AD3 DIO4 as the reset line.

## Firmware

The worker firmware is in:

```text
mandel_worker_attiny84a.c
```

Each ATtiny runs identical firmware. There is no per-chip address stored in firmware; the chip-select line acts as the address.

The firmware supports three simple commands:

```text
0xA0           PING
0xB1 row       RENDER ROW
0xB2           READ ROW
```

A ping returns `0x5A`.

The worker computes one row at a time. The row is stored as ASCII characters and read back by the host.

The firmware uses fixed-point math instead of floating point. The scale factor is 4096, so divisions by the scale factor were replaced with right shifts:

```c
int32_t zx2 = (zx * zx) >> 12;
int32_t zy2 = (zy * zy) >> 12;
int32_t zxy = (zx * zy) >> 12;
```

This made a noticeable difference on the ATtiny84A. The AVR has no hardware division, so avoiding software division in the inner loop reduced flash usage and improved row compute time.

The firmware also tri-states MISO whenever the worker is not selected. This is what allows all five workers to share one MISO line safely.

## Host script

The multi-worker host is in:

```text
ad3_mandel_host_multi.py
```

The host uses the Digilent WaveForms SDK through Python `ctypes`.

It handles:

* opening the Analog Discovery 3
* optionally enabling AD3 V+ target power
* bit-banging the shared SPI-style bus
* selecting workers using individual CS lines
* pinging all workers
* assigning render jobs
* polling for completed workers
* reading completed rows
* reconstructing the final ASCII image

The scheduler is intentionally simple: give one row to each worker, then whenever a worker finishes, read its result and assign it the next available row.

## Programming the ATtiny84A workers

The ATtiny84A chips were programmed using a separate AD3 AVR ISP flasher project. That project bit-bangs standard AVR ISP using the Analog Discovery 3 DigitalIO pins and supports signature read, flash programming, and verify.

The wiring I used for flashing matches the runtime bus as closely as possible:

```text
AD3 DIO4 -> RESET
AD3 DIO0 -> SCK
AD3 DIO1 -> MOSI
AD3 DIO2 <- MISO
```

Example flash command:

```powershell
python ad3_avr_isp.py mandel_worker.hex --device attiny84a `
  --pin-reset 4 `
  --pin-sck 0 `
  --pin-mosi 1 `
  --pin-miso 2 `
  --disable-vminus `
  --no-hold
```

All five chips run the same hex file.

## Building the firmware

```powershell
avr-gcc -mmcu=attiny84 -Os -DF_CPU=1000000UL -o mandel_worker.elf mandel_worker_attiny84a.c
avr-objcopy -O ihex -R .eeprom mandel_worker.elf mandel_worker.hex
```

I left the ATtiny fuses alone and used the default clock setup. The project is already slow enough to be funny, but changing fuses was not necessary to prove the distributed computing side.

## Running the cluster

First, test that all five workers respond:

```powershell
python ad3_mandel_host_multi.py --target-power --vplus 3.3 --cs-pins 3,5,6,7,8 --ping-only --bit-delay-us 1000
```

Expected output:

```text
worker 0 on DIO3: 0x5A OK
worker 1 on DIO5: 0x5A OK
worker 2 on DIO6: 0x5A OK
worker 3 on DIO7: 0x5A OK
worker 4 on DIO8: 0x5A OK
```

Then run a render:

```powershell
python ad3_mandel_host_multi.py --target-power --vplus 3.3 --cs-pins 3,5,6,7,8 --rows 40 --width 80 --bit-delay-us 1000 --ready-timeout 60 --out mandel_multi.txt
```

The output is an ASCII Mandelbrot image assembled from rows computed by different ATtiny workers.

## Example result

```text
                                           .....:::::..
                                         ......::=@=:.....
                                      ........:@@@@@@=:.......
                                    .........:-@@@@@@=.........
                                 ....:.=...::::+@@@@@::::.....:..
                              .......:@--::@=@@@@@@@@@@-+%:..:-...
                       ..............:-@@@@@@@@@@@@@@@@@@@@@@@-:...
                    ...............:--@@@@@@@@@@@@@@@@@@@@@@@%:....
              .....:-:::::-:::..::-@@@@@@@@@@@@@@@@@@@@@@@@@@@@@+:.
           .........:-@@@@@@@@@=:-@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@-..
        ........+:::@@@@@@@@@@@@@+@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@...
 .....::..:.::::+@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@=:....
 .....::..:.::::+@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@:....
          ........:===@@@@@@@@@@-=@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@:..
                    ...............:--%@@@@@@@@@@@@@@@@@@@@@@@:....
                       ..............:-@@@@@@@@@@@@@@@@@@@@@@@-:...
                              .......:%--::@=@@@@@@@@@@-+%:..:-...
                                    .........:-@@@@@@=.........
                                      ........:@@@@@@=:.......
                                         ......::=@=:.....
                                           .....:::::..
```

The breadboarded bus is not perfect and occasionally produces corrupted ASCII characters at higher bus speeds. I treated that as a known limitation of this version rather than turning the project into a full signal-integrity debugging exercise. The goal was to build and demonstrate the distributed embedded system.

## Performance notes

One 40×80 run with five workers completed in about 153 seconds using a conservative 1000 µs bit delay.

The row distribution was uneven, which is expected:

```text
worker 0: 12 rows
worker 1: 11 rows
worker 2: 4 rows
worker 3: 6 rows
worker 4: 7 rows
```

That uneven distribution is actually a good demonstration of dynamic scheduling. Some rows are much more expensive than others, so the fastest available worker gets the next row instead of assigning a fixed number of rows to each chip.

## Things I would improve next

* Add a checksum or CRC to each returned row
* Retry row reads if invalid characters are detected
* Use a cleaner bus driver or hardware SPI/USI
* Add a small backplane PCB instead of a breadboard
* Output a PNG instead of only ASCII
* Try an 8 MHz internal clock configuration
* Add timing/performance logging per row and per worker
* Build a small web page or README animation showing the render progressing

## Why I made this

I wanted a small project that was fun but still technically meaningful. The Mandelbrot output is mostly an excuse to build the full stack around it: a custom programmer, a shared embedded bus, small worker firmware, host-side scheduling, and enough debugging to make it real.

It ended up being a useful little demo of embedded systems, hardware/software integration, and distributed computing on very limited hardware.

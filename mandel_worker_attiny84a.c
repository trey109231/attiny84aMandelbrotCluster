#define F_CPU 1000000UL

#include <avr/io.h>
#include <stdint.h>

#define WIDTH       80
#define HEIGHT      40
#define MAX_ITER    40
#define SCALE       4096L   // Q20.12-ish fixed point

#define CMD_PING    0xA0
#define CMD_RENDER  0xB1
#define CMD_READ    0xB2

// ATtiny84A pins
// Runtime wiring:
//   PA4 / pin 9 -> SCK
//   PA6 / pin 7 -> MOSI
//   PA5 / pin 8 -> MISO
//   PA7 / pin 6 -> CS
#define PIN_SCK     PA4
#define PIN_MISO    PA5
#define PIN_MOSI    PA6
#define PIN_CS      PA7

static uint8_t row_buf[WIDTH];

static inline uint8_t sck_high(void)
{
    return (PINA & (1 << PIN_SCK));
}

static inline uint8_t mosi_high(void)
{
    return (PINA & (1 << PIN_MOSI));
}

static inline uint8_t cs_low(void)
{
    return !(PINA & (1 << PIN_CS));
}

static inline void miso_drive(void)
{
    DDRA |= (1 << PIN_MISO);
}

static inline void miso_float(void)
{
    DDRA &= ~(1 << PIN_MISO);
}

static inline void miso_high(void)
{
    PORTA |= (1 << PIN_MISO);
}

static inline void miso_low(void)
{
    PORTA &= ~(1 << PIN_MISO);
}

static uint8_t spi_slave_xfer(uint8_t out)
{
    uint8_t in = 0;

    for (uint8_t bit = 0x80; bit != 0; bit >>= 1) {
        // Wait for clock low before setting next output bit.
        while (cs_low() && sck_high()) {
        }

        if (out & bit) {
            miso_high();
        } else {
            miso_low();
        }

        // Wait for rising edge.
        while (cs_low() && !sck_high()) {
        }

        if (!cs_low()) {
            break;
        }

        if (mosi_high()) {
            in |= bit;
        }

        // Wait for falling edge.
        while (cs_low() && sck_high()) {
        }
    }

    return in;
}

static uint8_t mandel_pixel(int32_t cx, int32_t cy)
{
    int32_t zx = 0;
    int32_t zy = 0;

    for (uint8_t i = 0; i < MAX_ITER; i++) {
        int32_t zx2 = (zx * zx) >> 12;
        int32_t zy2 = (zy * zy) >> 12;

        if ((zx2 + zy2) > (4L * SCALE)) {
            return i;
        }

        int32_t zxy = (zx * zy) >> 12;

        zy = 2L * zxy + cy;
        zx = zx2 - zy2 + cx;
    }

    return MAX_ITER;
}

static char iter_to_ascii(uint8_t iter)
{
    static const char palette[] = " .:-=+*#%@";
    const uint8_t n = sizeof(palette) - 2;

    if (iter >= MAX_ITER) {
        return '@';
    }

    uint8_t idx = ((uint16_t)iter * n) / MAX_ITER;
    return palette[idx];
}

static void compute_row(uint8_t row)
{
    if (row >= HEIGHT) {
        row = HEIGHT - 1;
    }

    // Mandelbrot viewport:
    // x: -2.0 to +1.0
    // y: -1.0 to +1.0
    const int32_t x_min = -2L * SCALE;
    const int32_t y_min = -1L * SCALE;

    const int32_t x_step = (3L * SCALE) / (WIDTH - 1);
    const int32_t y_step = (2L * SCALE) / (HEIGHT - 1);

    int32_t cy = y_min + ((int32_t)row * y_step);

    for (uint8_t x = 0; x < WIDTH; x++) {
        int32_t cx = x_min + ((int32_t)x * x_step);
        uint8_t iter = mandel_pixel(cx, cy);
        row_buf[x] = (uint8_t)iter_to_ascii(iter);
    }
}

static void pins_init(void)
{
    // Inputs: SCK, MOSI, CS
    DDRA &= ~((1 << PIN_SCK) | (1 << PIN_MOSI) | (1 << PIN_CS));

    // Pull CS high so the worker idles if disconnected.
    PORTA |= (1 << PIN_CS);

    // MISO floats when not selected.
    miso_float();
    miso_low();
}

int main(void)
{
    pins_init();

    // Important: do NOT compute Mandelbrot before entering the command loop.
    // At 1 MHz, the fixed-point math is slow enough that the host may ping
    // before the worker is listening. Fill the row buffer with dummy data instead.
    for (uint8_t i = 0; i < WIDTH; i++) {
        row_buf[i] = '.';
    }

    while (1) {
        // Wait for CS low.
        while (!cs_low()) {
            miso_float();
        }

        miso_drive();

        uint8_t cmd = spi_slave_xfer(0x00);

        if (cmd == CMD_PING) {
            spi_slave_xfer(0x5A);

        } else if (cmd == CMD_RENDER) {
            uint8_t row = spi_slave_xfer(0x00);
            compute_row(row);

        } else if (cmd == CMD_READ) {
            for (uint8_t i = 0; i < WIDTH; i++) {
                spi_slave_xfer(row_buf[i]);
            }

        } else {
            spi_slave_xfer(0xEE);
        }

        // Wait for transaction end.
        while (cs_low()) {
        }

        miso_float();
    }
}
#ifndef ORCHARD_CORNER_H
#define ORCHARD_CORNER_H

#include <math.h>
#include <stdint.h>

/* A panel with rounded corners cuts the outer bottom corners off the keys.
 * The keyboard keeps a strip below its last row (like the home indicator's
 * on iOS) and draws that row a little narrower. Every value is in logical
 * pixels. The row's outer key corner is itself an arc of radius `rounding`,
 * centred (side + rounding, below + rounding) from the panel's edges; the
 * arc's farthest point from the panel's corner circle (centre (R, R)) is
 * hypot(R - cx, R - cy) + rounding, and it must stay within R. The key
 * border (a pixel or so inside the key's rectangle) only adds slack and is
 * not counted.
 *
 * The strip is that of the 45 degree arc point plus ORCHARD_CORNER_MARGIN
 * (the same margin is then required of the arc as a whole); the side inset is
 * the smallest that leaves the arc inside the circle by that margin too. A
 * panel without a corner (radius 0) has neither. */
#define ORCHARD_CORNER_MARGIN 2.0

struct orchard_corner {
    uint32_t below; /* strip under the last row */
    uint32_t side;  /* the last row's distance from each side edge */
};

/* How far the farthest point of the outer key corner is outside the panel's
 * corner circle: negative inside. */
static inline double
orchard_corner_outside(double radius, double rounding, struct orchard_corner c)
{
    return hypot(radius - (c.side + rounding), radius - (c.below + rounding)) + rounding - radius;
}

/* The logical radius of a panel corner: physical pixels over the output's scale. */
static inline double
orchard_corner_radius(double physical_radius, double scale)
{
    return (physical_radius > 0.0 && scale > 0.0) ? physical_radius / scale : 0.0;
}

static inline struct orchard_corner
orchard_corner_insets(double radius, double rounding)
{
    struct orchard_corner c = {0, 0};
    if (!(radius > 0.0))
        return c;
    if (rounding > radius)
        rounding = radius;
    const double diagonal = 1.0 - 0.70710678118654752440;
    c.below = (uint32_t)ceil((radius - rounding) * diagonal + ORCHARD_CORNER_MARGIN);
    while (c.side < radius &&
           orchard_corner_outside(radius, rounding, c) > -ORCHARD_CORNER_MARGIN)
        c.side++;
    return c;
}

/* A key's rectangle [x, x + w) of a row `width` wide, drawn in the row
 * narrowed by `side` on each end. */
static inline void
orchard_corner_narrow(uint32_t *x, uint32_t *w, uint32_t width, uint32_t side)
{
    if (!side || width <= side * 2)
        return;
    const uint64_t inner = width - side * 2;
    const uint32_t left = side + (uint32_t)(((uint64_t)*x * inner) / width);
    const uint32_t right = side + (uint32_t)((((uint64_t)*x + *w) * inner) / width);
    *x = left;
    *w = right - left;
}

#endif

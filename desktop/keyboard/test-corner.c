#include <assert.h>
#include <math.h>
#include <stdio.h>
#include "orchard-corner.h"

static void expect(double physical, double scale, uint32_t below, uint32_t side)
{
    const double radius = orchard_corner_radius(physical, scale);
    const struct orchard_corner c = orchard_corner_insets(radius, 7);
    if (c.below != below || c.side != side)
        printf("radius %.1f: below %u side %u\n", radius, c.below, c.side);
    assert(c.below == below && c.side == side);
    /* The key corner's farthest point is inside the panel by the margin... */
    assert(orchard_corner_outside(radius, 7, c) <= -ORCHARD_CORNER_MARGIN);
    /* ...and not wasting more than a pixel or so of room beyond it. */
    assert(orchard_corner_outside(radius, 7, c) > -ORCHARD_CORNER_MARGIN - 1.0);
    /* One pixel less at either edge and clearance is gone: the check bites. */
    struct orchard_corner less = c;
    if (less.side) less.side--;
    assert(orchard_corner_outside(radius, 7, less) > -ORCHARD_CORNER_MARGIN);
    assert(c.below < radius);
}

int main(void)
{
    /* iPhone XS Max, 1242x2688, corner 117 physical px. */
    expect(117, 3.0, 12, 10);
    expect(117, 2.5, 14, 13);
    /* iPhone XR, 828x1792, corner 83. */
    expect(83, 2.0, 13, 11);
    expect(83, 2.5, 10, 9);
    expect(83, 3.0, 9, 7);
    /* iPad Pro, corner 36 at scale 2 (an 18 px radius, a key rounded 7). */
    expect(36, 2.0, 6, 4);

    /* No corner, or no scale: no strip, no narrowing. */
    struct orchard_corner none = orchard_corner_insets(orchard_corner_radius(0, 3.0), 7);
    assert(none.below == 0 && none.side == 0);
    none = orchard_corner_insets(orchard_corner_radius(117, 0), 7);
    assert(none.below == 0 && none.side == 0);
    none = orchard_corner_insets(-5, 7);
    assert(none.below == 0 && none.side == 0);

    /* A corner smaller than a key's own rounding: the strip is its margin. */
    struct orchard_corner tiny = orchard_corner_insets(3, 7);
    assert(tiny.below == 2 && tiny.side <= 3);

    /* Narrowing keeps a row contiguous and inside both insets. */
    uint32_t x0 = 0, w0 = 40, x1 = 40, w1 = 60, width = 100;
    orchard_corner_narrow(&x0, &w0, width, 10, 10);
    orchard_corner_narrow(&x1, &w1, width, 10, 10);
    assert(x0 == 10 && x0 + w0 == x1 && x1 + w1 == 90);
    uint32_t x = 5, w = 7;
    orchard_corner_narrow(&x, &w, width, 0, 0);
    assert(x == 5 && w == 7);                           /* no inset, no change */
    x0 = 0; w0 = 40; x1 = 40; w1 = 60;
    orchard_corner_narrow(&x0, &w0, width, 0, 30);      /* only the notch's side */
    orchard_corner_narrow(&x1, &w1, width, 0, 30);
    assert(x0 == 0 && x0 + w0 == x1 && x1 + w1 == 70);

    /* The notch's edge for each transform: wl_output numbering, mirror swaps sides. */
    assert(orchard_notch_edge(0) == ORCHARD_EDGE_NONE);
    assert(orchard_notch_edge(1) == ORCHARD_EDGE_RIGHT);   /* 90 */
    assert(orchard_notch_edge(2) == ORCHARD_EDGE_BOTTOM);  /* 180 */
    assert(orchard_notch_edge(3) == ORCHARD_EDGE_LEFT);    /* 270 */
    assert(orchard_notch_edge(4) == ORCHARD_EDGE_NONE);    /* flipped */
    assert(orchard_notch_edge(5) == ORCHARD_EDGE_LEFT);    /* flipped-90 */
    assert(orchard_notch_edge(6) == ORCHARD_EDGE_BOTTOM);  /* flipped-180 */
    assert(orchard_notch_edge(7) == ORCHARD_EDGE_RIGHT);   /* flipped-270 */
    assert(orchard_notch_edge(-1) == ORCHARD_EDGE_NONE && orchard_notch_edge(8) == ORCHARD_EDGE_NONE);

    /* The notch's depth (90 physical px on 1242x2688, 67 on 828x1792) at each scale. */
    assert(orchard_notch_inset(90, 3.0) == 30);
    assert(orchard_notch_inset(90, 2.5) == 36);
    assert(orchard_notch_inset(67, 2.0) == 34);
    assert(orchard_notch_inset(67, 2.5) == 27);
    assert(orchard_notch_inset(0, 3.0) == 0 && orchard_notch_inset(90, 0) == 0);

    puts("Corner: insets at each scale and panel, no corner, narrowing, notch edges and depths OK");
    return 0;
}

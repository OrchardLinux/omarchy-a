#include "session.h"

// N42, 12H321, /backlight/milliAmps2DACTablePart{1,2}. AppleARMBacklight
// interpolates these over [0,3] and [3,25] mA (kernelcache 0x804c2c48).
static const uint16_t low_current[] = {
    0, 0, 0, 0, 0, 53, 113, 164, 208, 247, 281, 313, 341, 368, 392, 415,
    436, 456, 475, 493, 510, 526, 541, 556, 570, 583, 596, 609, 621, 632, 643, 654,
    665, 675, 685, 694, 703, 712, 721, 730, 738, 746, 754, 762, 770, 777, 784, 791,
    798, 805, 812, 818, 825, 831, 837, 843, 849, 855, 861, 866, 872, 877, 882, 888,
    893, 898, 903, 908, 913, 918, 922, 927, 932, 936, 941, 945, 950, 954, 958, 962,
    966, 971, 975, 979, 983, 986, 990, 994, 998, 1002, 1005, 1009, 1013, 1016, 1020, 1023,
    1027, 1030, 1033, 1037, 1040, 1043, 1047, 1050, 1053, 1056, 1059, 1062, 1065, 1068, 1071, 1074,
    1077, 1080, 1083, 1086, 1089, 1092, 1095, 1097, 1100, 1103, 1105, 1108, 1111, 1113, 1116, 1119,
    1121, 1124, 1126, 1129, 1131, 1134, 1136, 1139, 1141, 1144, 1146, 1148, 1151, 1153, 1155, 1158,
    1160, 1162, 1165, 1167, 1169, 1171, 1174, 1176, 1178, 1180, 1182, 1184, 1186, 1189, 1191, 1193,
    1195, 1197, 1199, 1201, 1203, 1205, 1207, 1209, 1211, 1213, 1215, 1217, 1219, 1221, 1222, 1224,
    1226, 1228, 1230, 1232, 1234, 1235, 1237, 1239, 1241, 1243, 1244, 1246, 1248, 1250, 1251, 1253,
    1255, 1257, 1258, 1260, 1262, 1263, 1265, 1267, 1268, 1270, 1272, 1273, 1275, 1276, 1278, 1280,
    1281, 1283, 1284, 1286, 1288, 1289, 1291, 1292, 1294, 1295, 1297, 1298, 1300, 1301, 1303, 1304,
    1306, 1307, 1309, 1310, 1311, 1313, 1314, 1316, 1317, 1319, 1320, 1321, 1323, 1324, 1326, 1327,
    1328, 1330, 1331, 1332, 1334, 1335, 1337, 1338, 1339, 1341, 1342, 1343, 1344, 1346, 1347, 1348,
};
static const uint16_t high_current[] = {
    1348, 1367, 1384, 1401, 1417, 1432, 1446, 1460, 1473, 1486, 1499, 1510, 1522, 1533, 1544, 1554,
    1564, 1574, 1583, 1592, 1601, 1610, 1618, 1627, 1635, 1643, 1650, 1658, 1665, 1672, 1680, 1686,
    1693, 1700, 1706, 1713, 1719, 1725, 1731, 1737, 1743, 1748, 1754, 1759, 1765, 1770, 1775, 1781,
    1786, 1791, 1796, 1801, 1805, 1810, 1815, 1819, 1824, 1828, 1833, 1837, 1841, 1846, 1850, 1854,
    1858, 1862, 1866, 1870, 1874, 1878, 1881, 1885, 1889, 1892, 1896, 1900, 1903, 1907, 1910, 1914,
    1917, 1920, 1924, 1927, 1930, 1934, 1937, 1940, 1943, 1946, 1949, 1952, 1955, 1958, 1961, 1964,
    1967, 1970, 1973, 1976, 1979, 1981, 1984, 1987, 1990, 1992, 1995, 1998, 2000, 2003, 2006, 2008,
    2011, 2013, 2016, 2018, 2021, 2023, 2026, 2028, 2031, 2033, 2035, 2038, 2040, 2042, 2045, 2047,
};

struct knot {
    double x, y;
};

// CoreBrightness::DefaultCurve 0x27356bc8, default index 1. Above 2000 lux,
// IlluminanceToLuminance continues the ray from the origin through the last knot.
static const struct knot n42_curve[] = {{0, 380941. / 65536}, {30, 100}, {2000, 100 + 1970 * (40. / 420)}};
// UpdateTimeConstantTable 0x2735e5dc and DurationFromPerceptualDelta 0x27364348.
static const struct knot n42_up[] = {{0, 5}, {.04, 5}, {.1, 2.5 * 1.714}, {.2, 2.5 * 1.143}, {.3, 2.5}};

#define LENGTH(a) (sizeof(a) / sizeof((a)[0]))
static const struct light_profile n42 = {
    .board = "apple,n42ap", .backlight = "apple-lm3534", .maximum = 2047,
    .interval = .25, .samples = 8, .up_threshold = .10, .down_threshold = .20,
    .curve = n42_curve, .points = LENGTH(n42_curve),
    .up_duration = n42_up, .durations = LENGTH(n42_up), .down_secs = 60,
    // backboardd 0x20e04, AABC::SetAutoBrightnessStatus / UpdateDisplayBrightness_Block6.
    .fast_window = 5, .fast_interval = .1, .fast_threshold = .001, .fast_large_delta = .15, .fast_secs = .2,
    // Captured factory backlight-calibration: 5.5 mA mid, 20 mA max, 530 nits at 20 mA.
    // 0x804c10c0 derives panel limits with the ADT's Q16 mA-to-nits polynomial.
    .min_nits = 432904. / 65536, .max_nits = 34640800. / 65536,
    .max_lux = (465 - 380941. / 65536) * .5 / .06366197764873505,
    .nits_at_reference = 530, .linear_q16 = 1099259, .quadratic_q16 = 218153,
    .low_dac = low_current, .low_count = LENGTH(low_current), .split_ma = 3,
    .high_dac = high_current, .high_count = LENGTH(high_current), .max_ma = 25,
};

const struct light_profile *light_profile_find(const char *panel, int maximum)
{
    if (strcmp(panel, n42.backlight) || maximum != n42.maximum)
        return NULL;
    const char *path = env_or("IPAD_ALS_COMPATIBLE_FILE", "/sys/firmware/devicetree/base/compatible");
    FILE *f = fopen(path, "re");
    if (!f)
        return NULL;
    char *item = NULL;
    size_t capacity = 0;
    bool match = false;
    while (getdelim(&item, &capacity, 0, f) > 0 && !match)
        match = !strcmp(item, n42.board);
    free(item);
    fclose(f);
    return match ? &n42 : NULL;
}

static double interpolate(const struct knot *table, size_t count, double x)
{
    for (size_t i = 1; i < count; i++) {
        if (x <= table[i].x) {
            double weight = (x - table[i - 1].x) / (table[i].x - table[i - 1].x);
            return table[i - 1].y + weight * (table[i].y - table[i - 1].y);
        }
    }
    return table[count - 1].y;
}

double light_profile_duration(const struct light_profile *p, double delta)
{
    return delta < 0 ? p->down_secs : interpolate(p->up_duration, p->durations, delta);
}

// Keep the kernel's Q16 truncations before rounding the final interpolated DAC.
int light_profile_dac(const struct light_profile *p, double nits)
{
    int64_t relative = (int64_t)(nits * 65536) / p->nits_at_reference;
    int64_t ma = (relative * p->linear_q16 >> 16) +
                 ((relative * relative >> 16) * p->quadratic_q16 >> 16);
    const uint16_t *table = p->low_dac;
    size_t count = p->low_count;
    int span = p->split_ma;
    if (ma > p->split_ma * 65536) {
        ma -= p->split_ma * 65536;
        table = p->high_dac;
        count = p->high_count;
        span = p->max_ma - p->split_ma;
    }
    int64_t position = (ma / span) * (count - 1);
    size_t i = position >> 16;
    if (i >= count - 1)
        return table[count - 1];
    return table[i] + (((position & 65535) * (table[i + 1] - table[i]) + 32768) >> 16);
}

int light_profile_target(const struct light_profile *p, double lux)
{
    lux = fmin(p->max_lux, fmax(0, lux));
    struct knot end = p->curve[p->points - 1];
    double nits = lux > end.x ? end.y * lux / end.x : interpolate(p->curve, p->points, lux);
    return light_profile_dac(p, fmax(p->min_nits, fmin(p->max_nits, nits)));
}

// Invert the LUT once at each fade endpoint. Manual settings can be outside
// the automatic range. Keep the fade continuous all the way to those levels.
double light_profile_nits(const struct light_profile *p, int raw)
{
    double low = 0, high = p->max_nits * 2;
    for (int i = 0; i < 24; i++) {
        double mid = (low + high) / 2;
        if (light_profile_dac(p, mid) < raw)
            low = mid;
        else
            high = mid;
    }
    return high;
}

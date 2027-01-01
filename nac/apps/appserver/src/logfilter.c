/* Takes the private data out of the logs (logfilter.h). */
#define _GNU_SOURCE
#include <ctype.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

#include "logfilter.h"

#define FAKE_LAT 30.0
#define FAKE_LON (-40.0)
#define NEAR 1.5                /* degrees from a position that was seen: this can be one too */
#define AREAS 32
#define LEARN_MIN 5             /* shorter names are only replaced where a key says what they are */
#define MAX_VALUES 20000
#define BUCKETS 4096

enum type { T_TEXT, T_STREET, T_CITY, T_REGION, T_POSTCODE, T_HOUSE, T_WIFI, T_NAME, T_PHONE, T_MAC, T_VIN, T_EMAIL,
            T_IP, T_URL, T_SERIAL, T_NODE, T_HOST, TYPES };
static const char *const type_names[TYPES] = { "text", "street", "city", "region", "postcode", "house", "wifi", "name",
    "phone", "mac", "vin", "email", "ip", "url", "serial", "node", "host" };

struct value { char *text; size_t len; enum type type; unsigned number; struct value *next, *next_word; };
struct buf { char *p; size_t len, size; };

struct logfilter {
    int writing, failed;
    int have_lat, have_lon, from_gps;
    double lat0, lon0, scale;   /* the first position; metres per degree of longitude there / at FAKE_LAT */
    double last_lat;
    double areas[AREAS][2];     /* positions that were seen (latitude, longitude), about a degree apart */
    int area_count, guessing;
    struct value *values[BUCKETS], *words[BUCKETS];
    unsigned numbers[TYPES], count;
    struct buf out, in, msg;    /* a text's result; DLT not handled yet; a DLT message's result */
};

/* ---- buffers ------------------------------------------------------------- */

static void put(struct logfilter *f, struct buf *b, const void *p, size_t n)
{
    if (b->len + n + 1 > b->size) {
        size_t size = (b->len + n + 1) * 2 + 256;
        char *bigger = realloc(b->p, size);
        if (!bigger) {
            f->failed = 1;
            return;
        }
        b->p = bigger;
        b->size = size;
    }
    if (n)
        memcpy(b->p + b->len, p, n);
    b->len += n;
    b->p[b->len] = '\0';
}

static void puts_out(struct logfilter *f, const char *s)
{
    put(f, &f->out, s, strlen(s));
}

/* ---- the stand-ins ------------------------------------------------------- */

static unsigned hash(const char *s, size_t n)
{
    unsigned h = 2166136261u;
    while (n--)
        h = (h ^ (unsigned char)tolower((unsigned char)*s++)) * 16777619u;
    return h % BUCKETS;
}

static int hex(int c)
{
    return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
}

/* Qt and JSON write a letter as a backslash, u and four digits, others with x and
 * two: as UTF-8, so that it is the same name everywhere */
static size_t plain(const char *s, size_t n, char *to, size_t size)
{
    size_t k = 0;
    for (size_t i = 0; i < n && k + 4 < size;) {
        unsigned c = 0;
        size_t digits = 0, max = 0;
        if (s[i] == '\\' && i + 2 < n && (s[i + 1] == 'u' || s[i + 1] == 'x'))
            max = s[i + 1] == 'u' ? 4 : 2;
        while (digits < max && i + 2 + digits < n && hex(s[i + 2 + digits]) >= 0) {
            c = c << 4 | (unsigned)hex(s[i + 2 + digits]);
            digits++;
        }
        if (!digits) {
            to[k++] = s[i++];
            continue;
        }
        if (max == 2 || c < 0x80) {
            to[k++] = (char)c;
        } else if (c < 0x800) {
            to[k++] = (char)(0xc0 | c >> 6);
            to[k++] = (char)(0x80 | (c & 0x3f));
        } else {
            to[k++] = (char)(0xe0 | c >> 12);
            to[k++] = (char)(0x80 | (c >> 6 & 0x3f));
            to[k++] = (char)(0x80 | (c & 0x3f));
        }
        i += 2 + digits;
    }
    return k;
}

static struct value *find(struct logfilter *f, const char *s, size_t n)
{
    for (struct value *v = f->values[hash(s, n)]; v; v = v->next)
        if (v->len == n && !strncasecmp(v->text, s, n))
            return v;
    return NULL;
}

static int is_word(int c)
{
    return isalnum(c) || c == '_' || c >= 0x80;
}

/* Whether a value is looked for everywhere, also without a key. Not when it can be
 * an ordinary word: "Navigation" is a name too, after "name". */
static int learnable(enum type type, const char *s, size_t n)
{
    int digits = 0, others = 0;
    for (size_t i = 0; i < n; i++) {
        digits += isdigit((unsigned char)s[i]) != 0;
        others += s[i] == ' ' || s[i] == '-' || s[i] == '\'' || (unsigned char)s[i] >= 0x80;
    }
    if (n < LEARN_MIN || !is_word((unsigned char)*s))
        return 0;
    switch (type) {
    case T_NAME: return (digits || others) && !strchr(s, ':') && !strchr(s, '/');
    case T_HOST: return digits || others;
    case T_PHONE: return digits >= 7;
    case T_SERIAL: return digits >= 2;
    case T_STREET: case T_CITY: case T_WIFI: case T_MAC: case T_VIN: case T_EMAIL: return 1;
    default: return 0;
    }
}

/* Writes the stand-in of a value */
static void stand_in(struct logfilter *f, enum type type, const char *s, size_t n)
{
    char text[512], name[48];
    while (n && isspace((unsigned char)*s)) {
        s++;
        n--;
    }
    while (n && isspace((unsigned char)s[n - 1]))
        n--;
    size_t len = plain(s, n, text, sizeof text);
    if (!len)
        return;
    struct value *v = find(f, text, len);
    if (!v && f->count < MAX_VALUES && (v = calloc(1, sizeof *v)) != NULL) {
        v->text = malloc(len + 1);
        if (!v->text) {
            free(v);
            v = NULL;
        } else {
            memcpy(v->text, text, len);
            v->text[len] = '\0';
            v->len = len;
            v->type = type;
            v->number = ++f->numbers[type];
            unsigned h = hash(text, len);
            v->next = f->values[h];
            f->values[h] = v;
            f->count++;
            if (learnable(type, v->text, len)) {
                h = hash(text, 3);
                v->next_word = f->words[h];
                f->words[h] = v;
            }
        }
    }
    if (v)
        snprintf(name, sizeof name, "%s-%u", type_names[v->type], v->number);
    else
        snprintf(name, sizeof name, "<%s>", type_names[type]);
    puts_out(f, name);
}

/* ---- positions ----------------------------------------------------------- */

struct number { double value; int decimals, digits, sign; size_t len; };

/* A number at s, not in front of more letters; 0 when there is none */
static int number(const char *s, size_t n, struct number *x)
{
    size_t i = 0;
    memset(x, 0, sizeof *x);
    if (i < n && (s[i] == '-' || s[i] == '+'))
        x->sign = s[i++];
    double value = 0, unit = 1;
    size_t start = i;
    while (i < n && isdigit((unsigned char)s[i]))
        value = value * 10 + (s[i++] - '0');
    x->digits = (int)(i - start);
    if (!x->digits)
        return 0;
    if (i + 1 < n && s[i] == '.' && isdigit((unsigned char)s[i + 1])) {
        i++;
        while (i < n && isdigit((unsigned char)s[i])) {
            value = value * 10 + (s[i++] - '0');
            unit *= 10;
            x->decimals++;
        }
        if (i + 1 < n && s[i] == '.' && isdigit((unsigned char)s[i + 1]))   /* an IP address or a version */
            return 0;
    }
    if (i < n && (isalnum((unsigned char)s[i]) || s[i] == '_'))
        return 0;
    x->value = value / unit * (x->sign == '-' ? -1 : 1);
    x->len = i;
    return 1;
}

static void put_number(struct logfilter *f, double v, const struct number *like)
{
    char text[400];
    snprintf(text, sizeof text, like->sign == '+' ? "%+.*f" : "%.*f", like->decimals < 20 ? like->decimals : 20, v);
    puts_out(f, text);
}

static double moved(const struct logfilter *f, int is_lon, double v)
{
    return is_lon ? (v - f->lon0) * f->scale + FAKE_LON : v - f->lat0 + FAKE_LAT;
}

static int near(const struct logfilter *f, int is_lon, double v)
{
    for (int i = 0; i < f->area_count; i++)
        if (fabs(v - f->areas[i][is_lon]) < NEAR)
            return 1;
    return 0;
}

static int near_both(const struct logfilter *f, double lat, double lon, double degrees)
{
    for (int i = 0; i < f->area_count; i++)
        if (fabs(lat - f->areas[i][0]) < degrees && fabs(lon - f->areas[i][1]) < degrees)
            return 1;
    return 0;
}

/* Where the drive started: for a number by itself, which can be anything */
static int near_start(const struct logfilter *f, double lat)
{
    return f->have_lat && fabs(lat - f->lat0) < NEAR;
}

static void set_start(struct logfilter *f, int is_lon, double v)
{
    if (is_lon) {
        f->lon0 = v;
        f->have_lon = 1;
    } else {
        f->lat0 = v;
        f->scale = cos(v * M_PI / 180) / cos(FAKE_LAT * M_PI / 180);
        f->have_lat = 1;
    }
}

/* A fix of the GPS: the first one is where the drive starts. Other positions can
 * come before it (the map's default, a stored destination); they only count when
 * there is no GPS. Not while writing: everything has to move by the same. */
static void gps_start(struct logfilter *f, const struct number *lat, const struct number *lon)
{
    if (f->from_gps || f->writing || lat->value == 0 || lon->value == 0 || fabs(lat->value) > 90 || fabs(lon->value) > 180)
        return;
    set_start(f, 0, lat->value);
    set_start(f, 1, lon->value);
    f->from_gps = 1;
}

/* A latitude or longitude, known as such from its key or its place. Zero and
 * impossible ones stay. */
static void put_position(struct logfilter *f, int is_lon, const struct number *x)
{
    static const double units[] = { 1e7, 1e6, 1e5, 3.6e6 };
    double v = x->value, unit = 1, max = is_lon ? 180 : 90;
    if (!x->decimals && x->digits > 3) {
        size_t i = 0;
        while (i < sizeof units / sizeof *units && !near(f, is_lon, v / units[i]))
            i++;
        if (i == sizeof units / sizeof *units) {
            puts_out(f, "<position>");
            return;
        }
        unit = units[i];
        v /= unit;
    } else if (v == 0 || fabs(v) > max) {
        put_number(f, v, x);
        return;
    } else if (!x->decimals) {          /* whole degrees */
        puts_out(f, "<position>");
        return;
    }
    if (!(is_lon ? f->have_lon : f->have_lat))
        set_start(f, is_lon, v);
    if (!is_lon) {
        f->last_lat = v;
    } else if (f->last_lat != 0 && !f->guessing && f->area_count < AREAS && !near_both(f, f->last_lat, v, 1)) {
        f->areas[f->area_count][0] = f->last_lat;
        f->areas[f->area_count++][1] = v;
    }
    if (!f->have_lat) {                 /* the longitude needs it */
        puts_out(f, "<position>");
        return;
    }
    put_number(f, moved(f, is_lon, v) * unit, x);
}

/* ---- what a text has ----------------------------------------------------- */

enum flags {
    NAV = 1,            /* can have positions without a key: numbers that fit are taken for one */
    NET = 2,
    KERNEL = 4,         /* what is in quotes is no name */
    JOURNAL = 8,
    OWN = 16,           /* our apps' */
    PARTS = 32,         /* "name:" is a part of the program */
    RECORDS = 128,      /* the positioning service's own (position_record) */
    MAIL = 64,          /* the text has an @ */
};

static size_t skip_to(const char *s, size_t n, const char *ends);
static size_t match_mac(const char *s, size_t n, char *digits);

static int starts(const char *s, size_t n, const char *with)
{
    size_t k = strlen(with);
    return n >= k && !memcmp(s, with, k);
}

static int same(const char *s, size_t n, const char *word)
{
    return strlen(word) == n && !strncasecmp(s, word, n);
}

static int contains(const char *s, size_t n, const char *word)
{
    size_t k = strlen(word);
    for (size_t i = 0; i + k <= n; i++)
        if (!strncasecmp(s + i, word, k))
            return 1;
    return 0;
}

/* What a quoted text is, from the last of these words in front of it */
static enum type type_before(const char *s, size_t n)
{
    static const struct { const char *word; enum type type; } keys[] = {
        { "ssid", T_WIFI }, { "hotspotname", T_WIFI }, { "hotspot", T_WIFI }, { "servicename", T_WIFI },
        { "service name", T_WIFI }, { "of service", T_WIFI }, { "streetname", T_STREET }, { "street", T_STREET },
        { "road", T_STREET }, { "side ", T_STREET }, { "signposttext", T_STREET }, { "cityname", T_CITY }, { "city", T_CITY },
        { "countryname", T_REGION }, { "countrycode", T_REGION }, { "country", T_REGION }, { "postalcode", T_POSTCODE },
        { "postal_code", T_POSTCODE }, { "housenumber", T_HOUSE }, { "phone", T_PHONE }, { "number", T_PHONE },
        { "serial", T_SERIAL }, { "name", T_NAME }, { "alias", T_NAME },
    };
    size_t from = n > 40 ? n - 40 : 0;
    while (n > from) {
        for (size_t i = 0; i < sizeof keys / sizeof *keys; i++) {
            size_t k = strlen(keys[i].word);
            if (n >= k && !strncasecmp(s + n - k, keys[i].word, k))
                return keys[i].type;
        }
        n--;
    }
    return T_TEXT;
}

/* The same for an argument of its own: the word has to be the last one */
static enum type type_at_end(const char *s, size_t n)
{
    while (n && strchr(" :=", s[n - 1]))
        n--;
    size_t from = n;
    while (from && is_word((unsigned char)s[from - 1]))
        from--;
    static const char *const ends[] = { "name", "number", "ssid", "street", "city", "country", "code", "alias", "serial",
                                        "phone", "hotspot", "text" };
    for (size_t i = 0; i < sizeof ends / sizeof *ends; i++) {
        size_t len = strlen(ends[i]);
        if (n - from >= len && !strncasecmp(s + n - len, ends[i], len))
            return type_before(s + from, n - from);
    }
    return T_TEXT;
}

static int ident_only(const char *s, size_t n, const char *more)
{
    for (size_t i = 0; i < n; i++)
        if (!isalnum((unsigned char)s[i]) && s[i] != '_' && !strchr(more, s[i]))
            return 0;
    return n > 0;
}

/* Quoted texts that are the programs' own */
static int own_text(const char *s, size_t n)
{
    static const char *const begins[] = { "com.", "org.", "shared.", "continental.", "CEA.", "/com/", "/org/", "/dev/",
        "/run/", "/sys/", "/usr/", "/net/connman/", "AAP_DEVICE_usb:", "PIM_" };
    static const char *const words[] = { "psk", "wep", "wps", "psk wps", "none", "open", "wpa2", "wifi", "ethernet", "bluetooth",
        "cellular", "usb", "Wired", "online", "offline", "ready", "idle", "association", "configuration", "disconnect",
        "failure", "Strength", "State", "Timeservers", "Nameservers", "Domains", "Proxy", "IPv4", "IPv6", "IPv4.Configuration",
        "IPv6.Configuration", "Security", "Favorite", "Immutable", "AutoConnect", "Roaming", "Error", "Type", "Name",
        "true", "false", "NULL", "dhcp", "off", "auto", "manual", "fixed", "Started", "Peugeot", "Citroen", "DS", "Opel",
        "aap_guidance", "ATB", "id", "action", "reply", "request", "status", "subscribe", "payload", "ubi" };
    char mac[13];
    size_t i = skip_to(s, n, "_");
    if (i + 13 < n && (same(s, i, "wifi") || same(s, i, "ethernet") || same(s, i, "bluetooth")) &&
        match_mac(s + i + 1, n - i - 1, mac))
        return 1;                       /* connman's name of a service */
    i = 0;
    for (size_t k = 0; k < sizeof words / sizeof *words; k++)
        if (same(s, n, words[k]))
            return 1;
    for (size_t k = 0; k < sizeof begins / sizeof *begins; k++)
        if (starts(s, n, begins[k]))
            return 1;
    /* [CONNSRV][AAPL][VEHICLE] CAAPVehicleManager::sltTimer */
    while (i < n && s[i] == '[') {
        size_t end = i + 1;
        while (end < n && (isupper((unsigned char)s[end]) || isdigit((unsigned char)s[end]) || s[end] == '_'))
            end++;
        if (end == n || s[end] != ']')
            return 0;
        i = end + 1;
    }
    if (i && i < n && s[i] == ' ')
        i++;
    if (contains(s + i, n - i, "::") && ident_only(s + i, n - i, ":~"))
        return 1;
    /* 3(Calculated) */
    for (i = 0; i < n && isdigit((unsigned char)s[i]); i++)
        ;
    return i && i < n && s[i] == '(' && s[n - 1] == ')' && ident_only(s + i, n - i, "(), ");
}

static int digits_in(const char *s, size_t n)
{
    int count = 0;
    for (size_t i = 0; i < n; i++)
        count += isdigit((unsigned char)s[i]) != 0;
    return count;
}

/* Only digits and the signs of numbers */
static int numeric(const char *s, size_t n)
{
    for (size_t i = 0; i < n; i++)
        if (!isdigit((unsigned char)s[i]) && !strchr("+-.,:;/()% ", s[i]))
            return 0;
    return 1;
}

static size_t match_mac(const char *s, size_t n, char *digits)
{
    size_t k = 0, i = 0;
    char sep = 0;
    while (k < 12 && i + 1 < n && hex(s[i]) >= 0 && hex(s[i + 1]) >= 0) {
        digits[k++] = (char)tolower((unsigned char)s[i]);
        digits[k++] = (char)tolower((unsigned char)s[i + 1]);
        i += 2;
        if (k == 12)
            break;
        if (k == 2)
            sep = i < n && (s[i] == ':' || s[i] == '-' || s[i] == '_' || s[i] == '.') ? s[i] : 0;
        if (sep) {
            if (i >= n || s[i] != sep)
                return 0;
            i++;
        }
    }
    if (k < 12 || (i < n && isalnum((unsigned char)s[i])) ||
        (sep && i + 2 < n && s[i] == sep && hex(s[i + 1]) >= 0 && hex(s[i + 2]) >= 0))
        return 0;
    digits[12] = '\0';
    return i;
}

static size_t match_vin(const char *s, size_t n)
{
    int letters = 0, digits = 0;
    if (n < 17 || (n > 17 && is_word((unsigned char)s[17])))
        return 0;
    for (int i = 0; i < 17; i++) {
        if (isdigit((unsigned char)s[i]))
            digits++;
        else if (isupper((unsigned char)s[i]) && s[i] != 'I' && s[i] != 'O' && s[i] != 'Q')
            letters++;
        else
            return 0;
    }
    return letters >= 3 && digits >= 5 ? 17 : 0;
}

/* IPv4. local: not an address on the internet, so it says nothing. 0: not an
 * address (44.06.44.22 is a firmware). */
static size_t match_ip(const char *s, size_t n, int *local)
{
    int part[4];
    size_t i = 0;
    for (int k = 0; k < 4; k++) {
        size_t start = i;
        part[k] = 0;
        while (i < n && isdigit((unsigned char)s[i]) && i - start < 4)
            part[k] = part[k] * 10 + (s[i++] - '0');
        if (i == start || (s[start] == '0' && i - start > 1) || part[k] > 255)
            return 0;
        if (k < 3 && (i >= n || s[i++] != '.'))
            return 0;
    }
    if (i < n && (is_word((unsigned char)s[i]) || (s[i] == '.' && i + 1 < n && isdigit((unsigned char)s[i + 1]))))
        return 0;
    *local = part[0] < 2 || part[0] == 10 || part[0] == 127 || part[0] >= 224 || (part[0] == 192 && part[1] == 168) ||
             (part[0] == 172 && part[1] >= 16 && part[1] < 32) || (part[0] == 169 && part[1] == 254);
    return i;
}

/* IPv6 (its second half can be made from the MAC address): fe80:, fd.., 2... and two groups more */
static size_t match_ip6(const char *s, size_t n)
{
    size_t i = 0;
    int groups = 0, colons = 0;
    if (n < 6 || s[4] != ':' || !(starts(s, n, "fe80") || starts(s, n, "fd") || s[0] == '2'))
        return 0;
    while (i < n && (hex(s[i]) >= 0 || s[i] == ':')) {
        if (s[i] == ':')
            colons++;
        else if (i == 0 || s[i - 1] == ':')
            groups++;
        i++;
    }
    return colons >= 3 && groups >= 3 && !(i < n && is_word((unsigned char)s[i])) ? i : 0;
}

static size_t match_email(const char *s, size_t n)
{
    static const char *const units[] = { ".service", ".socket", ".timer", ".target", ".mount", ".device", ".path" };
    size_t i = 0, dot = 0;
    while (i < n && (isalnum((unsigned char)s[i]) || s[i] == '.' || s[i] == '_' || s[i] == '%' || s[i] == '+' || s[i] == '-'))
        i++;
    if (!i || i + 3 >= n || s[i] != '@')
        return 0;
    for (i++; i < n && (isalnum((unsigned char)s[i]) || s[i] == '.' || s[i] == '-'); i++)
        if (s[i] == '.')
            dot = i;
    if (!dot || i - dot < 3)
        return 0;
    for (size_t k = 0; k < sizeof units / sizeof *units; k++)
        if (same(s + dot, i - dot, units[k]))
            return 0;
    return i;
}

/* The keys whose value, without quotes, goes up to the next comma or bracket */
static int value_key(const char *s, size_t n, enum type *type)
{
    static const struct { const char *key; enum type type; } keys[] = {
        { "street", T_STREET }, { "streetname", T_STREET }, { "city", T_CITY }, { "cityname", T_CITY },
        { "country", T_REGION }, { "countryname", T_REGION }, { "countrycode", T_REGION }, { "postal_code", T_POSTCODE },
        { "postalcode", T_POSTCODE }, { "intersection", T_STREET }, { "crossing", T_STREET }, { "housenumber", T_HOUSE },
        { "signposttext", T_STREET }, { "roadnumbers", T_STREET },
        { "ssid", T_WIFI }, { "essid", T_WIFI }, { "wifi_name", T_WIFI }, { "imei", T_SERIAL }, { "imsi", T_SERIAL },
        { "iccid", T_SERIAL }, { "serialnumber", T_SERIAL }, { "serial", T_SERIAL }, { "iserial", T_SERIAL },
        { "friendlyname", T_NAME }, { "devicename", T_NAME }, { "device_name", T_NAME },
    };
    for (size_t i = 0; i < sizeof keys / sizeof *keys; i++)
        if (same(s, n, keys[i].key)) {
            *type = keys[i].type;
            return 1;
        }
    return 0;
}

static int secret_key(const char *s, size_t n)
{
    static const char *const keys[] = { "psk", "passphrase", "password", "passwd", "passkey", "pincode", "pin_code", "wep_key0",
        "wpa_psk", "sae_password", "linkkey", "link_key", "token" };
    for (size_t i = 0; i < sizeof keys / sizeof *keys; i++)
        if (same(s, n, keys[i]))
            return 1;
    return 0;
}

/* -1: not a position's key, 0: latitude, 1: longitude. *loose: a short word
 * that means other things too */
static int position_key(const char *s, size_t n, int *loose)
{
    *loose = 0;
    if (contains(s, n, "latitude"))
        return 0;
    if (contains(s, n, "longitude"))
        return 1;
    if (n > 3 && !memcmp(s + n - 3, "Lat", 3))
        return 0;
    if (n > 3 && !memcmp(s + n - 3, "Lon", 3))
        return 1;
    *loose = 1;
    if (same(s, n, "lat"))
        return 0;
    return same(s, n, "lon") || same(s, n, "long") || same(s, n, "lng") ? 1 : -1;
}

static void filter(struct logfilter *f, const char *s, size_t n, int flags);

/* The text between two quotes */
static void quoted(struct logfilter *f, const char *s, size_t n, enum type type, int flags)
{
    char mac[13];
    if (!n || (type == T_TEXT && n < 3 && !isdigit((unsigned char)*s))) {
        put(f, &f->out, s, n);
    } else if (match_mac(s, n, mac) == n || match_vin(s, n) == n) {
        filter(f, s, n, flags);
    } else if (numeric(s, n)) {
        if (type == T_PHONE || type == T_HOUSE || type == T_POSTCODE || (digits_in(s, n) >= 7 && !memchr(s, '.', n)))
            stand_in(f, type == T_TEXT ? T_PHONE : type, s, n);
        else
            filter(f, s, n, flags);
    } else if (own_text(s, n)) {
        filter(f, s, n, flags);
    } else {
        stand_in(f, type, s, n);
    }
}

/* <our MAC>_<the network's name in hex>_managed_psk, the end of /net/connman/service/wifi_...,
 * also without the MAC; 0: something else */
static size_t connman_wifi(struct logfilter *f, const char *s, size_t n)
{
    char mac[13], name[65];
    size_t i = 0, k = 0;
    if (n > 13 && match_mac(s, n, mac) == 12 && s[12] == '_')
        i = 13;
    size_t start = i;
    while (i + 1 < n && hex(s[i]) >= 0 && hex(s[i + 1]) >= 0 && k < sizeof name - 1) {
        name[k++] = (char)(hex(s[i]) << 4 | hex(s[i + 1]));
        i += 2;
    }
    if (!k || !(starts(s + i, n - i, "_managed") || starts(s + i, n - i, "_adhoc")))
        return 0;
    if (start) {
        stand_in(f, T_MAC, mac, 12);
        puts_out(f, "_");
    }
    stand_in(f, T_WIFI, name, k);
    return i;
}

/* 50 69 78 65 6c ...: a dump, with the same as text behind it. How many pairs;
 * *letters: one of them has a to f. */
static size_t hex_pairs(const char *s, size_t n, int *letters)
{
    size_t pairs = 0;
    *letters = 0;
    for (size_t i = 0; i + 1 < n && hex(s[i]) >= 0 && hex(s[i + 1]) >= 0 && (i + 2 == n || s[i + 2] == ' '); i += 3) {
        *letters |= hex(s[i]) > 9 || hex(s[i + 1]) > 9;
        pairs++;
    }
    return pairs;
}

/* 0x50 0x69 0x78 ...: an address, or a name on its way to the instrument cluster.
 * Returns its length; 0: neither. */
static size_t hex_bytes(struct logfilter *f, const char *s, size_t i, size_t n)
{
    const char *p = s + i;
    char bytes[256], mac[13];
    size_t left = n - i, at = 0, end = 0, count = 0, from = i > 24 ? i - 24 : 0;
    while (at + 3 < left && p[at] == '0' && p[at + 1] == 'x' && hex(p[at + 2]) >= 0 && hex(p[at + 3]) >= 0 &&
           !(at + 4 < left && isalnum((unsigned char)p[at + 4])) && count < sizeof bytes) {
        bytes[count++] = (char)(hex(p[at + 2]) << 4 | hex(p[at + 3]));
        end = at += 4;
        while (at < left && (p[at] == ' ' || p[at] == ','))
            at++;
    }
    int street = contains(s + from, i - from, "NOM_RUE");
    if (count == 6) {
        for (int k = 0; k < 6; k++)
            snprintf(mac + 2 * k, 3, "%02x", (unsigned char)bytes[k]);
        if (contains(s + from, i - from, "addr") || find(f, mac, 12)) {
            stand_in(f, T_MAC, mac, 12);
            return end;
        }
    }
    while (count && !bytes[count - 1])
        count--;
    if (!count || (count < 4 && !street))
        return 0;
    for (size_t k = 0; k < count && !street; k++)
        if ((unsigned char)bytes[k] < ' ')
            return 0;                   /* numbers */
    stand_in(f, street ? T_STREET : T_TEXT, bytes, count);
    return end;
}

/* Two numbers next to each other that are a position of this drive, in either
 * order: how the positioning service and the map write them, without keys. Or
 * latitude, something about it, longitude. */
static size_t pair(struct logfilter *f, const char *s, size_t n, const struct number *a)
{
    struct number b, between;
    size_t i = a->len;
    if (a->decimals >= 3 && i < n && s[i] == ',' && number(s + i + 1, n - i - 1, &between)) {
        size_t second = i + 1 + between.len + 1;
        if (second < n && s[second - 1] == ',' && number(s + second, n - second, &b) && b.decimals >= 3 &&
            !near_both(f, a->value, between.value, NEAR) && !near_both(f, between.value, a->value, NEAR) &&
            near_both(f, a->value, b.value, NEAR)) {
            f->guessing = 1;            /* it must not widen where the next one is looked for */
            put_position(f, 0, a);
            put(f, &f->out, s + i, second - i);
            put_position(f, 1, &b);
            f->guessing = 0;
            return second + b.len;
        }
    }
    while (i < n && (s[i] == ' ' || s[i] == ',' || s[i] == '/' || s[i] == ';'))
        i++;
    if (i == a->len || i > a->len + 4 || !a->decimals || !number(s + i, n - i, &b) || !b.decimals ||
        (a->decimals < 3 && b.decimals < 3))    /* one can have lost its zeros */
        return 0;
    int lon_first = near_both(f, b.value, a->value, NEAR);
    if (!lon_first && !near_both(f, a->value, b.value, NEAR))
        return 0;
    f->guessing = 1;
    put_position(f, lon_first, a);
    put(f, &f->out, s + a->len, i - a->len);
    put_position(f, !lon_first, &b);
    f->guessing = 0;
    return i + b.len;
}

/* N 53.1234, E 16.1234 */
static size_t compass(struct logfilter *f, const char *s, size_t n)
{
    struct number lat, lon;
    size_t i = 1, gap, k;
    while (i < n && s[i] == ' ')
        i++;
    if (i == 1 || !number(s + i, n - i, &lat) || lat.sign)
        return 0;
    gap = i + lat.len;
    k = gap;
    while (k < n && (s[k] == ',' || s[k] == ' '))
        k++;
    if (k == gap || k >= n || (s[k] != 'E' && s[k] != 'W'))
        return 0;
    size_t letter = k++;
    while (k < n && s[k] == ' ')
        k++;
    if (k == letter + 1 || !number(s + k, n - k, &lon) || lon.sign)
        return 0;
    if (s[0] == 'S')
        lat.value = -lat.value;
    if (s[letter] == 'W')
        lon.value = -lon.value;
    puts_out(f, "N ");                  /* as a signed number, which is clear too */
    put_position(f, 0, &lat);
    put(f, &f->out, s + gap, letter - gap);
    puts_out(f, "E ");
    put_position(f, 1, &lon);
    return k + lon.len;
}

/* A name that was learned somewhere, at the start of a word */
static const struct value *learned(struct logfilter *f, const char *s, size_t n)
{
    const struct value *best = NULL;
    if (n < LEARN_MIN)
        return NULL;
    for (const struct value *v = f->words[hash(s, 3)]; v; v = v->next_word)
        if (v->len <= n && (!best || v->len > best->len) && !strncasecmp(v->text, s, v->len) &&
            (v->len == n || !is_word((unsigned char)s[v->len]) || s[v->len] == '_'))
            best = v;
    return best;
}

static size_t skip_to(const char *s, size_t n, const char *ends)
{
    size_t i = 0;
    while (i < n && !strchr(ends, s[i]))
        i++;
    return i;
}

/* After a key: the spaces, : and = in front of its value */
static size_t key_gap(const char *s, size_t n, int *sign)
{
    size_t i = 0;
    *sign = 0;
    while (i < n && (s[i] == ' ' || s[i] == '\t' || ((s[i] == ':' || s[i] == '=') && !*sign))) {
        if (s[i] == ':' || s[i] == '=')
            *sign = s[i];
        i++;
    }
    return i;
}

/* Where a network's name in '' ends: it can have a ' of its own */
static size_t network_end(const char *s, size_t n)
{
    static const char *const behind[] = { ")", ",", " freq", " wpa_", " due " };
    size_t line = skip_to(s, n, "\r\n"), last = line;
    for (size_t i = 0; i < line; i++) {
        if (s[i] != '\'')
            continue;
        last = i;
        if (i + 1 == line)
            return i;
        for (size_t k = 0; k < sizeof behind / sizeof *behind; k++)
            if (starts(s + i + 1, line - i - 1, behind[k]))
                return i;
    }
    return last;
}

/* The NAC's name in its network: the router can give it one, often with its own in it */
static void host(struct logfilter *f, const char *s, size_t n)
{
    if (same(s, n, "imx6x-std") || same(s, n, "localhost"))
        put(f, &f->out, s, n);
    else
        stand_in(f, T_HOST, s, n);
}

/* A word (letters, digits, _) at s, k long. Writes it with the value that belongs
 * to it, and returns how long both were; 0: nothing special. *address: a street
 * was just before, so "number" is the house's. */
static size_t word(struct logfilter *f, const char *s, size_t k, size_t n, int flags, int *address)
{
    struct number x;
    enum type type;
    int sign, loose;
    size_t gap = key_gap(s + k, n - k, &sign), at = k + gap, i;
    int is_lon;

    if (same(s, k, "ssid") && starts(s + k, n - k, " '")) {         /* wpa_supplicant: BSSID ... SSID 'x' freq */
        i = k + 2 + network_end(s + k + 2, n - k - 2);
        put(f, &f->out, s, k + 2);
        stand_in(f, T_WIFI, s + k + 2, i - k - 2);
        return i;
    }
    if ((same(s, k, "hostname") || same(s, k, "domainname")) && starts(s + k, n - k, " to ")) {
        at = k + 4 + (k + 4 < n && s[k + 4] == '<');
        i = at + skip_to(s + at, n - at, " >,;\"'\r\n");
        put(f, &f->out, s, at);
        host(f, s + at, i - at);
        return i;
    }

    if (!sign && gap < 2 && s[k < n ? k : 0] != ',')    /* most words: no value behind them */
        return 0;
    is_lon = position_key(s, k, &loose);
    if (is_lon >= 0 && gap && (sign || (!loose && gap > 1)) && number(s + at, n - at, &x)) {
        put(f, &f->out, s, at);
        put_position(f, is_lon, &x);
        return at + x.len;
    }
    if (sign && (same(s, k, "azimuth") || same(s, k, "elevation") || same(s, k, "elev") || same(s, k, "azim")) &&
        number(s + at, n - at, &x)) {       /* of the satellites: with the time they give the place */
        put(f, &f->out, s, at);
        puts_out(f, "<left out>");
        return at + x.len;
    }
    if (sign && at < n && secret_key(s, k) && (sign == '=' || s[at] == '"')) {
        put(f, &f->out, s, at);
        puts_out(f, "<secret>");
        if (s[at] == '"') {
            i = at + 1 + skip_to(s + at + 1, n - at - 1, "\"");
            return i < n ? i + 1 : n;
        }
        return at + skip_to(s + at, n - at, " ,;");
    }
    if (sign && at < n && s[at] == '\'') {
        if (!value_key(s, k, &type))
            type = type_before(s, k);
        if (type != T_TEXT) {
            i = at + 1 + (type == T_WIFI ? network_end(s + at + 1, n - at - 1) : skip_to(s + at + 1, n - at - 1, "'"));
            put(f, &f->out, s, at + 1);
            stand_in(f, type, s + at + 1, i - at - 1);
            return i;
        }
    }
    if (*address && sign == ':' && same(s, k, "number")) {
        *address = 0;
        i = at + skip_to(s + at, n - at, ",)\n");
        put(f, &f->out, s, at);
        stand_in(f, T_HOUSE, s + at, i - at);
        return i;
    }
    if (sign && at < n && s[at] != '"' && value_key(s, k, &type)) {
        *address |= same(s, k, "street");
        i = at + skip_to(s + at, n - at, ",;)]}|\n");
        for (size_t j = at; j + 1 < i; j++)         /* a settings file: the comment behind it */
            if (s[j] == ' ' && s[j + 1] == '#')
                i = j;
        put(f, &f->out, s, at);
        if (same(s + at, i - at, "NULL") || s[at] == '(' || (type == T_SERIAL && digits_in(s + at, i - at) < 2))
            put(f, &f->out, s + at, i - at);
        else
            stand_in(f, type, s + at, i - at);
        return i;
    }
    if (flags & NAV) {
        /* the map's own numbers for a place */
        if (sign == '=' && (same(s, k, "nodeFrom") || same(s, k, "nodeUpto") || same(s, k, "line") || same(s, k, "adminID") ||
                            same(s, k, "intermediate") || same(s, k, "locationHandle"))) {
            i = at + skip_to(s + at, n - at, " ,;)\n");
            put(f, &f->out, s, at);
            stand_in(f, T_NODE, s + at, i - at);
            return i;
        }
        if (sign == ':' && same(s, k, "points") && number(s + at, n - at, &x)) {
            i = at + skip_to(s + at, n - at, "(\n");
            put(f, &f->out, s, at);
            puts_out(f, "<position>");
            return i;
        }
        if (starts(s, n, "y,x)=(") && number(s + 6, n - 6, &x)) {
            struct number lon;
            i = 6 + x.len + 1;
            if (i < n && number(s + i, n - i, &lon)) {
                puts_out(f, "y,x)=(");
                put_position(f, 0, &x);
                puts_out(f, ",");
                put_position(f, 1, &lon);
                return i + lon.len;
            }
        }
    }
    return 0;
}

/* $GX,<time>,<longitude>,<latitude>,...: the positioning service's GPS fix */
static size_t gps_fix(struct logfilter *f, const char *s, size_t n)
{
    struct number lon, lat;
    size_t at = 4 + skip_to(s + 4, n - 4, ",") + 1, second;
    if (at >= n || !number(s + at, n - at, &lon))
        return 0;
    second = at + lon.len + 1;
    if (second >= n || !number(s + second, n - second, &lat))
        return 0;
    gps_start(f, &lat, &lon);
    put(f, &f->out, s, at);
    put_position(f, 1, &lon);
    puts_out(f, ",");
    put_position(f, 0, &lat);
    return second + lat.len;
}

/* POSITION   +53.123456/ +16.123456: the GNSS client */
static size_t gnss_client(struct logfilter *f, const char *s, size_t n)
{
    struct number lat, lon;
    size_t at = 9, second;
    while (at < n && s[at] == ' ')
        at++;
    if (!number(s + at, n - at, &lat) || !lat.decimals)
        return 0;
    second = at + lat.len;
    while (second < n && (s[second] == '/' || s[second] == ' '))
        second++;
    if (!number(s + second, n - second, &lon) || !lon.decimals)
        return 0;
    gps_start(f, &lat, &lon);
    put(f, &f->out, s, at);
    put_position(f, 0, &lat);
    put(f, &f->out, s + at + lat.len, second - at - lat.len);
    put_position(f, 1, &lon);
    return second + lon.len;
}

/* Something private at s, the start of a word: writes what replaces it and returns
 * its length. 0: nothing. */
static size_t special(struct logfilter *f, const char *s, size_t i, size_t n, int flags)
{
    const char *p = s + i;
    size_t left = n - i, k;
    unsigned char c = (unsigned char)*p;
    char mac[13];
    struct number x;
    int local, letters;

    if (c == '+' && left > 8) {
        for (k = 1; k < left && isdigit((unsigned char)p[k]); k++)
            ;
        if (k > 8 && k < 17 && !(k < left && p[k] == '.')) {
            stand_in(f, T_PHONE, p, k);
            return k;
        }
    }
    if (c == '$' && left > 6 && p[1] == 'G' && isupper((unsigned char)p[2]) && isupper((unsigned char)p[3]) &&
        isupper((unsigned char)p[4]) && isupper((unsigned char)p[5]) && p[6] == ',') {   /* NMEA */
        put(f, &f->out, p, 7);
        puts_out(f, "<position>");
        return skip_to(p, left, ";\r\n");
    }
    if (starts(p, left, "$GX,") && (k = gps_fix(f, p, left)) != 0)
        return k;
    if (starts(p, left, "POSITION ") && (k = gnss_client(f, p, left)) != 0)
        return k;
    if ((c == 'N' || c == 'S') && (k = compass(f, p, left)) != 0)
        return k;
    if (hex(c) >= 0) {
        if ((k = connman_wifi(f, p, left)) != 0)
            return k;
        size_t pairs = left > 5 && p[2] == ' ' ? hex_pairs(p, left, &letters) : 0;
        if (pairs) {
            size_t spaces = 0, gap = 3 * pairs - 1;
            while (spaces < i && s[spaces] == ' ')
                spaces++;
            /* the text's start, also behind "program[12]: " */
            int first = spaces == i || (i > 1 && p[-1] == ' ' && p[-2] == ':' && (i == 2 || p[-3] == ']'));
            while (gap < left && p[gap] == ' ')
                gap++;
            /* the last line of a dump can be short: 50 69       Pi */
            if (pairs >= 4 ? letters || (first && !(flags & KERNEL)) : first && (flags & JOURNAL) && gap >= 3 * pairs + 3) {
                puts_out(f, "<dump>");
                return skip_to(p, left, "\n");
            }
        }
        if ((k = match_mac(p, left, mac)) != 0) {
            letters = 0;
            for (int j = 0; j < 12; j++)
                letters |= mac[j] > '9';
            if (!strcmp(mac, "000000000000") || !strcmp(mac, "ffffffffffff") || 
                ((k == 12 || p[2] == '.') && !letters && !find(f, mac, 12)))
                put(f, &f->out, p, k);
            else
                stand_in(f, T_MAC, mac, 12);
            return k;
        }
        if ((k = match_ip6(p, left)) != 0) {
            stand_in(f, T_IP, p, k);
            return k;
        }
    }
    if (starts(p, left, "http://") || starts(p, left, "https://")) {
        k = skip_to(p, left, " \t\r\n\"'<>),");
        if (starts(p, left, "http://127.") || k == 7)
            put(f, &f->out, p, k);
        else
            stand_in(f, T_URL, p, k);
        return k;
    }
    if ((k = match_vin(p, left)) != 0) {
        stand_in(f, T_VIN, p, k);
        return k;
    }
    if (isalnum(c) && (flags & MAIL) && (k = match_email(p, left)) != 0) {
        stand_in(f, T_EMAIL, p, k);
        return k;
    }
    if (c == '0' && left > 3 && p[1] == 'x' && (k = hex_bytes(f, s, i, n)) != 0)
        return k;
    if (isdigit(c) && !(i > 1 && p[-1] == '.' && isdigit((unsigned char)p[-2])) && (k = match_ip(p, left, &local)) != 0) {
        if (local)
            put(f, &f->out, p, k);
        else
            stand_in(f, T_IP, p, k);
        return k;
    }
    if ((flags & NAV) && number(p, left, &x)) {
        if ((k = pair(f, p, left, &x)) != 0)
            return k;
        if ((x.decimals >= 5 && near_start(f, x.value)) ||
            (!x.decimals && (near_start(f, x.value / 1e7) || near_start(f, x.value / 1e6))))
            puts_out(f, "<position>");
        else
            put(f, &f->out, p, x.len);
        return x.len;
    }
    return 0;
}

/* Writes s to out without its private data */
static void filter(struct logfilter *f, const char *s, size_t n, int flags)
{
    int address = 0;
    flags = (flags & ~MAIL) | (n && memchr(s, '@', n) ? MAIL : 0);
    for (size_t i = 0, k; i < n; i += k) {
        const char *p = s + i;
        size_t left = n - i;
        unsigned char c = (unsigned char)*p, before = i ? (unsigned char)p[-1] : ' ';

        if (c == '"') {
            k = 1;
            while (k < left && p[k] != '"')
                k += p[k] == '\\' && k + 1 < left ? 2 : 1;
            if (k < left || !(flags & (KERNEL | OWN))) {    /* without its end: to the text's end */
                size_t len = (k < left ? k : left) - 1;
                puts_out(f, "\"");
                if (flags & KERNEL)
                    filter(f, p + 1, len, flags);
                else if (k + 1 < left && p[k + 1] == ':' && ident_only(p + 1, len, "."))
                    put(f, &f->out, p + 1, len);        /* a key */
                else
                    quoted(f, p + 1, len, type_before(s, i), flags);
                if (k < left)
                    puts_out(f, "\"");
                k = len + 1 + (k < left);
                /* "CEA.NAV.Position.Latitude": 53.1234 */
                int loose, sign, is_lon = len > 7 ? position_key(p + 1, len, &loose) : -1;
                size_t at = k + key_gap(p + k, left - k, &sign);
                struct number x;
                if (is_lon >= 0 && sign && number(p + at, left - at, &x)) {
                    put(f, &f->out, p + k, at - k);
                    put_position(f, is_lon, &x);
                    k = at + x.len;
                }
                continue;
            }
        }
        k = 1;
        if (!is_word(before) || before == '_') {
            size_t done = special(f, s, i, n, flags);
            if (!done && is_word(c)) {
                const struct value *v = learned(f, p, left);
                while (k < left && is_word((unsigned char)p[k]))
                    k++;
                if (v && v->len >= k) {
                    char name[48];
                    snprintf(name, sizeof name, "%s-%u", type_names[v->type], v->number);
                    puts_out(f, name);
                    done = v->len;
                } else if (isalpha(c)) {
                    done = word(f, p, k, left, flags, &address);
                }
                if (!done)              /* a part behind a _ is looked at by itself */
                    for (k = 1; k < left && is_word((unsigned char)p[k]) && p[k] != '_'; k++)
                        ;
            }
            if (done) {
                k = done;
                continue;
            }
        }
        put(f, &f->out, p, k);
    }
}

/* ---- the system log ------------------------------------------------------ */

/* The positioning service's records: <time>,<type>,... Most are the sensors', which
 * stay as they are. 62: the calculated position, 237 and 245: the GPS's. */
static void position_record(struct logfilter *f, const char *s, size_t n)
{
    static const char *const sensors[] = { "20", "23", "194", "208", "209" };
    size_t start[8], count = 1;
    struct number lat, lon;
    start[0] = 0;
    for (size_t i = 0; i < n && count < 8; i++)
        if (s[i] == ',')
            start[count++] = i + 1;
    if (count < 3) {
        puts_out(f, "<removed>");
        return;
    }
    const char *type = s + start[1];
    size_t len = start[2] - 1 - start[1];
    for (size_t i = 0; i < sizeof sensors / sizeof *sensors; i++)
        if (same(type, len, sensors[i])) {
            put(f, &f->out, s, n);
            return;
        }
    if (same(type, len, "16")) {        /* its settings */
        filter(f, s, n, OWN | KERNEL);
        return;
    }
    int lon_first = same(type, len, "62");
    if (count < 8 || (!lon_first && !same(type, len, "237") && !same(type, len, "245"))) {
        puts_out(f, "<removed>");
        return;
    }
    size_t a = start[lon_first ? 4 : 3], b = start[5];
    const char *at_lat = s + (lon_first ? b : a), *at_lon = s + (lon_first ? a : b);
    if (!number(at_lat, n - (size_t)(at_lat - s), &lat) || !number(at_lon, n - (size_t)(at_lon - s), &lon)) {
        int none = s[a] == ',' && s[b] == ',';      /* no position yet */
        if (none)
            put(f, &f->out, s, n);
        else
            puts_out(f, "<removed>");
        return;
    }
    put(f, &f->out, s, a);
    put_position(f, lon_first, lon_first ? &lon : &lat);
    a += lon_first ? lon.len : lat.len;
    put(f, &f->out, s + a, b - a);
    put_position(f, !lon_first, lon_first ? &lat : &lon);
    b += lon_first ? lat.len : lon.len;
    put(f, &f->out, s + b, n - b);
}

/* The sources whose text is kept, checked with real logs */
static const struct source { const char *app, *ctx; int flags; } sources[] = {
    /* where the car is, and the sensors */
    { "POSA", "POSL", RECORDS }, { "POSA", "POSA", 0 }, { "POSA", "GNSS", 0 }, { "POSA", "SNS", 0 },
    { "POSL", "PLOG", 0 }, { "POSL", "GNSS", 0 }, { "POSL", "SNS", 0 },
    { "Sens", "GPS", NAV }, { "Sens", "Sens", 0 }, { "Sens", "GYRO", 0 }, { "Sens", "CanP", 0 },
    /* the NAC's own navigation */
    { "NAVS", "NavA", NAV }, { "NAVS", "SSNE", NAV }, { "NAVK", "NavK", NAV },
    { "GEKI", "GeAd", NAV }, { "GEKI", "NaCo", NAV }, { "GEKI", "ReAd", NAV },
    /* the car's data service */
    { "CEAS", "NDM", NAV }, { "CEAS", "NDDM", NAV }, { "CEAS", "NVMG", NAV }, { "CEAS", "VDMN", 0 }, { "CEAC", "TCUT", NAV },
    /* Android Auto, CarPlay and the sound */
    { "AAPL", "422", 0 }, { "AAPL", "ACP", 0 }, { "AAPL", "GNSS", 0 }, { "AAPL", "ALMO", NAV }, { "AAPL", "SNS", 0 },
    { "CarP", "CarP", 0 }, { "CarP", "ACP", 0 }, { "CarP", "GNSS", 0 }, { "CarP", "ALMO", NAV }, { "CarP", "SNS", 0 },
    { "AAP", "409", PARTS },
    /* Wi-Fi and Bluetooth */
    { "CMAP", "CMAL", NET }, { "CMAP", "CMAF", NET }, { "WFAP", "WFAL", NET }, { "WFAP", "CMAF", NET }, { "WIFI", "WIFI", NET },
    { "BT1", "SVC", NET },
    /* the system */
    { "SYS", "JOUR", JOURNAL }, { "SYS", "KMSG", KERNEL }, { "SYS", "MEM", KERNEL }, { "SYS", "VMS", KERNEL },
    { "TOPC", "CPU", KERNEL }, { "NSM", "005", KERNEL }, { "NHM", "016", KERNEL },
};

/* The programs whose journal lines are kept: not btsvc_main (the phone book) */
static int journal_program(const char *s, size_t n)
{
    static const char *const programs[] = { "ApplicationFwkCore", "AudioManager", "CeaService", "PositioningApp", "WESTON",
        "connmand", "conn_AndroidAutoProjection.out", "AndroidAutoApp", "dbus", "dbus-daemon", "iptables_load.sh", "kernel",
        "nnmand", "staged-boot.sh", "swl-manager", "systemd", "systemd-journal", "systemd-journald", "systemd-tmpfiles",
        "systemd-udevd", "wifimgr", "wpa_supplicant", "nac-appserver", "start.sh" };
    for (size_t i = 0; i < sizeof programs / sizeof *programs; i++)
        if (same(s, n, programs[i]))
            return 1;
    return 0;
}

static const struct source *source(const char *app, const char *ctx)
{
    for (size_t i = 0; i < sizeof sources / sizeof *sources; i++)
        if (!strncmp(sources[i].app, app, 4) && !strncmp(sources[i].ctx, ctx, 4))
            return &sources[i];
    return NULL;
}

static uint32_t get(const unsigned char *p, int n, int big)
{
    uint32_t v = 0;
    for (int i = 0; i < n; i++)
        v |= (uint32_t)p[i] << 8 * (big ? n - 1 - i : i);
    return v;
}

#define DLT_FLOA 0x80u
#define DLT_STRG 0x200u
#define DLT_RAWD 0x400u
#define DLT_OTHERS 0x7900u      /* arrays, names with the values, fixed point, trace info, structs: not used here */

static void put_string(struct logfilter *f, uint32_t type, const char *s, size_t n, int big)
{
    unsigned char head[6];
    if (n > 60000)
        n = 60000;
    for (int i = 0; i < 4; i++)
        head[i] = (unsigned char)(type >> 8 * (big ? 3 - i : i));
    head[big ? 5 : 4] = (unsigned char)(n + 1);         /* with the zero at its end */
    head[big ? 4 : 5] = (unsigned char)((n + 1) >> 8);
    put(f, &f->msg, head, 6);
    put(f, &f->msg, s, n);
    put(f, &f->msg, "", 1);
}

/* The arguments of a message whose source is kept; 0 when they can't be read */
static int arguments(struct logfilter *f, const unsigned char *p, size_t n, int count, int big, int flags)
{
    static const unsigned char sizes[] = { 0, 1, 2, 4, 8, 16 };
    enum type type = T_TEXT;
    int removed = 0, part = 0;
    for (; count > 0; count--) {
        if (n < 4)
            return 0;
        uint32_t info = get(p, 4, big);
        size_t head = 4, size = (info & 15) < sizeof sizes ? sizes[info & 15] : 0;
        if (info & DLT_OTHERS)
            return 0;
        if (info & (DLT_STRG | DLT_RAWD)) {
            if (n < 6)
                return 0;
            head = 6;
            size = get(p + 4, 2, big);
        }
        if (n < head + size || (head == 4 && !size))
            return 0;
        if (info & DLT_RAWD) {
            put_string(f, DLT_STRG, "<data>", 6, big);
        } else if (info & DLT_STRG) {
            const char *s = (const char *)p + head;
            size_t len = strnlen(s, size);
            f->out.len = 0;
            if (flags & JOURNAL) {
                /* connmand[1234]: in an argument of its own, then the text */
                size_t name = skip_to(s, len, "[");
                if (name && name < len && s[len - 1] == ':' && ident_only(s, name, ".-@")) {
                    removed = !journal_program(s, name);
                } else if (removed && !numeric(s, len)) {
                    s = "<removed>";
                    len = 9;
                }
            }
            /* a value in an argument of its own, its name in the one before */
            if (flags & RECORDS)
                position_record(f, s, len);
            else if (type != T_TEXT && !(flags & (KERNEL | JOURNAL)) && len && *s != ':' && !(part && ident_only(s, len, "")))
                quoted(f, s, len, type, flags);
            else
                filter(f, s, len, flags);
            type = count > 1 ? type_at_end(s, len) : T_TEXT;
            part = (flags & PARTS) && same(s, len, "name:");
            put_string(f, info, f->out.len ? f->out.p : "", f->out.len, big);
        } else {
            double v = 0;
            float single;
            if ((info & DLT_FLOA) && size == 8) {
                memcpy(&v, p + 4, 8);
            } else if ((info & DLT_FLOA) && size == 4) {
                memcpy(&single, p + 4, 4);
                v = single;
            }
            if ((flags & NAV) && (info & DLT_FLOA) && (big || near(f, 0, v) || near(f, 1, v)))
                put_string(f, DLT_STRG, "<position>", 10, big);
            else
                put(f, &f->msg, p, head + size);
        }
        p += head + size;
        n -= head + size;
    }
    return 1;
}

/* One message, with its storage header, to f->msg */
static void message(struct logfilter *f, const unsigned char *p, size_t n)
{
    const unsigned char *h = p + 16;
    size_t at = 20 + (h[0] & 4 ? 4 : 0) + (h[0] & 8 ? 4 : 0) + (h[0] & 16 ? 4 : 0), args = at + 10;
    int big = (h[0] & 2) != 0;
    f->msg.len = 0;
    if (n < ((h[0] & 1) ? args : at))
        return;
    if (h[0] & 1) {
        const struct source *from = source((const char *)p + at + 2, (const char *)p + at + 6);
        int verbose = p[at] & 1;
        put(f, &f->msg, p, args);
        if (!(verbose && from && arguments(f, p + args, n - args, p[at + 1], big, from->flags)) && f->msg.p) {
            f->msg.len = args;
            if (verbose) {
                f->msg.p[at + 1] = 1;
                put_string(f, DLT_STRG, "<removed>", 9, big);
            } else {                    /* only the message's number */
                put(f, &f->msg, p + args, n - args < 4 ? n - args : 4);
            }
        }
    } else {                            /* without a source */
        put(f, &f->msg, p, at);
    }
    if (f->msg.len > 19) {
        size_t len = f->msg.len - 16;
        f->msg.p[18] = (char)(len >> 8);
        f->msg.p[19] = (char)len;
        if (len > 65535)                /* the texts only grow a little: never seen */
            f->msg.len = 0;
    }
}

int logfilter_dlt(struct logfilter *f, const void *data, size_t len, int end, logfilter_out out, void *ctx)
{
    size_t at = 0;
    put(f, &f->in, data, len);
    while (!f->failed && at + 20 <= f->in.len) {
        const unsigned char *p = (const unsigned char *)f->in.p + at;
        size_t n = 16 + get(p + 18, 2, 1);
        if (memcmp(p, "DLT\1", 4) || n < 20) {  /* damaged: to the next message */
            at++;
            continue;
        }
        if (at + n > f->in.len)
            break;
        message(f, p, n);
        if (f->writing && f->msg.len && out(ctx, f->msg.p, f->msg.len) != 0)
            return -1;
        at += n;
    }
    if (at) {
        f->in.len -= at;
        memmove(f->in.p, f->in.p + at, f->in.len);
    }
    if (end)
        f->in.len = 0;
    return f->failed ? -1 : 0;
}

/* ---- texts --------------------------------------------------------------- */

/* A line of our apps' logs. aawifi-events.log has lines of the journal in it, behind "  | ":
 * the name of the NAC in them can be one from another network, which today's journal doesn't have. */
static void app_line(struct logfilter *f, const char *s, size_t n)
{
    size_t at = 4, end;
    if (starts(s, n, "  | ")) {
        for (int i = 0; i < 3; i++) {               /* Jan  1 10:00:00 */
            at += skip_to(s + at, n - at, " ");
            while (at < n && s[at] == ' ')
                at++;
        }
        end = at + skip_to(s + at, n - at, " ");
        if (at > 12 && end < n && s[at - 4] == ':' && ident_only(s + at, end - at, ".-")) {
            put(f, &f->out, s, at);
            host(f, s + at, end - at);
            s += end;
            n -= end;
        }
    }
    filter(f, s, n, OWN);
}

/* A line of nac-aanav.log: the texts that aren't the hook's own are names */
static void json_line(struct logfilter *f, const char *s, size_t n)
{
    static const char *const own[] = { "type", "msg", "levels", "version", "lanes" };
    const char *key = "";
    size_t key_len = 0;
    for (size_t i = 0; i < n;) {
        if (s[i] != '"') {
            put(f, &f->out, s + i++, 1);
            continue;
        }
        size_t end = i + 1;
        while (end < n && s[end] != '"')
            end += s[end] == '\\' ? 2 : 1;
        if (end > n)
            end = n;
        int is_key = end + 1 < n && s[end + 1] == ':', keep = is_key;
        for (size_t k = 0; !keep && k < sizeof own / sizeof *own; k++)
            keep = same(key, key_len, own[k]);
        puts_out(f, "\"");
        if (keep)
            put(f, &f->out, s + i + 1, end - i - 1);
        else
            stand_in(f, same(key, key_len, "road") ? T_STREET : T_NAME, s + i + 1, end - i - 1);
        if (end < n)
            puts_out(f, "\"");
        if (is_key) {
            key = s + i + 1;
            key_len = end - i - 1;
        }
        i = end + 1;
    }
}

/* time ms,lat,lon,valid,speed m/s,heading,valid,map limit,metres,road,tomtom limit,tomtom metres,from,sent,navigation.
 * A road's name can have commas: the five fields after it are counted from the end. */
static void speedlimit_line(struct logfilter *f, const char *s, size_t n)
{
    size_t commas[64], count = 0;
    struct number lat, lon;
    for (size_t i = 0; i < n && count < 64; i++)
        if (s[i] == ',')
            commas[count++] = i;
    if (starts(s, n, "time ms,")) {
        put(f, &f->out, s, n);
        return;
    }
    if (count < 14 || count == 64 || !number(s + commas[0] + 1, n - commas[0] - 1, &lat) ||
        !number(s + commas[1] + 1, n - commas[1] - 1, &lon)) {
        puts_out(f, "<removed>");
        return;
    }
    put(f, &f->out, s, commas[0] + 1);
    put_position(f, 0, &lat);
    puts_out(f, ",");
    put_position(f, 1, &lon);
    put(f, &f->out, s + commas[2], commas[8] + 1 - commas[2]);
    stand_in(f, T_STREET, s + commas[8] + 1, commas[count - 5] - commas[8] - 1);
    put(f, &f->out, s + commas[count - 5], n - commas[count - 5]);
}

/* Dec 29 15:07:35 nac connmand[1234]: text */
static void journal_line(struct logfilter *f, const char *s, size_t n)
{
    size_t i = 0, name_at = 0;
    for (int spaces = 0; i < n && spaces < 4; i++)
        if (s[i] == ' ' && (i + 1 == n || s[i + 1] != ' ')) {
            if (++spaces == 3)
                name_at = i + 1;
        }
    size_t name = skip_to(s + i, n - i, "[:");
    size_t text = i + skip_to(s + i, n - i, ":");
    if (starts(s, n, "-- ")) {
        put(f, &f->out, s, n);
    } else if (text < n && name && ident_only(s + i, name, ".-@")) {
        put(f, &f->out, s, name_at);
        host(f, s + name_at, i - 1 - name_at);
        put(f, &f->out, s + i - 1, text - i + 1);
        if (journal_program(s + i, name))
            filter(f, s + text, n - text, same(s + i, name, "kernel") || same(s + i, name, "systemd") ? KERNEL : JOURNAL);
        else
            puts_out(f, ": <removed>");
    } else {
        puts_out(f, "<removed>");
    }
}

const char *logfilter_text(struct logfilter *f, enum logfilter_kind kind, const char *line, size_t len, size_t *out_len)
{
    f->out.len = 0;
    put(f, &f->out, "", 0);
    switch (kind) {
    case LOGFILTER_JSON: json_line(f, line, len); break;
    case LOGFILTER_SPEEDLIMIT: speedlimit_line(f, line, len); break;
    case LOGFILTER_JOURNAL: journal_line(f, line, len); break;
    case LOGFILTER_KERNEL: filter(f, line, len, KERNEL); break;
    case LOGFILTER_APP: app_line(f, line, len); break;
    }
    if (f->failed)
        return NULL;
    *out_len = f->out.len;
    return f->out.p;
}

struct logfilter *logfilter_new(void)
{
    return calloc(1, sizeof(struct logfilter));
}

void logfilter_write(struct logfilter *f)
{
    f->writing = 1;
    f->in.len = 0;
}

void logfilter_free(struct logfilter *f)
{
    if (!f)
        return;
    for (int i = 0; i < BUCKETS; i++)
        for (struct value *v = f->values[i], *next; v; v = next) {
            next = v->next;
            free(v->text);
            free(v);
        }
    free(f->out.p);
    free(f->in.p);
    free(f->msg.p);
    free(f);
}

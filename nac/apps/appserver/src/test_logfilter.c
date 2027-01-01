/* Unit tests for logfilter.c, with made-up names and places in the forms the
 * NAC's logs have. Built natively. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "logfilter.h"

static int failures;
#define CHECK(cond, ...) do { if (!(cond)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); \
                              printf(__VA_ARGS__); printf("\n"); } } while (0)

static const char *text(struct logfilter *f, enum logfilter_kind kind, const char *line)
{
    size_t len;
    const char *s = logfilter_text(f, kind, line, strlen(line), &len);
    return s ? s : "(null)";
}

#define IS(kind, in, want) do { const char *got_ = text(f, kind, in); \
    CHECK(!strcmp(got_, want), "%s\n  gives %s\n  not   %s", in, got_, want); } while (0)

/* ---- DLT ---------------------------------------------------------------- */

static unsigned char dlt[65536];
static size_t dlt_len;
static char got[65536];
static size_t got_len;

static int collect(void *ctx, const void *data, size_t len)
{
    (void)ctx;
    if (got_len + len > sizeof got)
        return 1;
    memcpy(got + got_len, data, len);
    got_len += len;
    return 0;
}

/* A verbose message with up to three strings, as dlt-receive stores it */
static void add(const char *app, const char *ctx, const char *a, const char *b, const char *c)
{
    const char *args[] = { a, b, c };
    unsigned char *p = dlt + dlt_len;
    size_t n = 38;
    memset(p, 0, n);
    memcpy(p, "DLT\1", 4);
    memcpy(p + 12, "ECU1", 4);
    p[16] = 0x35;                       /* extended header, ECU, timestamp; little endian */
    memcpy(p + 20, "ECU1", 4);
    p[28] = 0x41;
    memcpy(p + 30, app, strlen(app));
    memcpy(p + 34, ctx, strlen(ctx));
    for (int i = 0; i < 3 && args[i]; i++) {
        size_t len = strlen(args[i]) + 1;
        memcpy(p + n, "\0\2\0\0", 4);
        p[n + 4] = (unsigned char)len;
        p[n + 5] = (unsigned char)(len >> 8);
        memcpy(p + n + 6, args[i], len);
        n += 6 + len;
        p[29]++;
    }
    p[18] = (unsigned char)((n - 16) >> 8);
    p[19] = (unsigned char)(n - 16);
    dlt_len += n;
}

static int has(const char *s)
{
    return memmem(got, got_len, s, strlen(s)) != NULL;
}

/* Both passes, in pieces of a given size; the result has to be whole messages */
static void run(size_t piece)
{
    struct logfilter *f = logfilter_new();
    got_len = 0;
    for (int pass = 0; pass < 2; pass++) {
        if (pass)
            logfilter_write(f);
        for (size_t i = 0; i < dlt_len; i += piece)
            CHECK(logfilter_dlt(f, dlt + i, dlt_len - i < piece ? dlt_len - i : piece, i + piece >= dlt_len, collect, NULL) == 0,
                  "dlt");
    }
    logfilter_free(f);
    size_t at = 0;
    while (at + 20 <= got_len && !memcmp(got + at, "DLT\1", 4))
        at += 16 + (size_t)((unsigned char)got[at + 18] << 8 | (unsigned char)got[at + 19]);
    CHECK(at == got_len, "whole messages: %zu of %zu", at, got_len);
}

static void test_dlt(void)
{
    add("WIFI", "WIFI", "scan: saw Blue House 7 again", NULL, NULL);     /* before it is known as a name */
    add("CarP", "GNSS", "GNSS_CLIENT: POSITION   +10.500000/ +20.250000, Alt: 99.00m, Head: 1.00", NULL, NULL);
    add("POSA", "POSL", "12.5,62,1,3,20.250100,10.500200,7.0,10.5,20.25,0", NULL, NULL);
    add("POSL", "PLOG", "5,1,$GX,5,20.2500000,10.5003000,1.0", NULL, NULL);
    add("GEKI", "GeAd", "aCurrentStatus 10.5003, 20.2503, aPreviousStatus 10.5001, 20.2501", NULL, NULL);
    add("AAPL", "422", "\"[CONNSRV][AAPL][VEHICLE] CAAPSensor::setReportLocation\" alt: 99 long: 202501000 lat: 105002000 speed: 3",
        NULL, NULL);
    add("CBAP", "CBAL", "phoneNumber: \"+1555010999\" Anna Example", NULL, NULL);
    add("SYS", "JOUR", "12.5", "btsvc_main[77]:", "contact Anna Example");
    add("SYS", "JOUR", "12.5", "wpa_supplicant[78]:", "wlan0: selected BSS 02:aa:bb:cc:dd:0e ssid='Blue House 7'");
    add("CMAP", "CMAL", "objectPath \"/net/connman/service/wifi_02aabbccdd01_426c756520486f7573652037_managed_psk\"", NULL, NULL);
    add("NAVS", "SSNE", "ID_EXPORT_NAV_ZOOM(0x1A9).NOM_RUE(624) = 0x4c 0x6f 0x6e 0x67 0x20 0x4c 0x61 0x6e 0x65 ", NULL, NULL);
    add("NAVS", "NavA", "setStreetName(const QString&) \"Long Lane\"", NULL, NULL);
    add("POSA", "POSL", "12.5,245,0,10.50020000,0.5,20.25010000,1.5,99.5,", NULL, NULL);
    add("POSA", "POSL", "12.5,194,0,10.500100,20.250100,1,2,3", NULL, NULL);
    add("POSA", "POSL", "12.5,999,0,10.500100,20.250100,1,2,3", NULL, NULL);
    add("AAP", "409", "name:", "Navigation", "msg:");
    add("CEAS", "VDMN", "Topic found: CEA.Vehicle.VIN with value VF3ABCDEF12345678", NULL, NULL);
    for (size_t piece = 1; piece < 3000; piece = piece * 7 + 3) {
        run(piece);
        CHECK(has("saw wifi-1 again"), "a name without quotes, learned later");
        CHECK(has("POSITION   +30.000000/ -40.000000, Alt: 99.00m, Head: 1.00"), "the first position");
        CHECK(has("12.5,62,1,3,-39.999886,30.000200,7.0,10.5,20.25,0"), "no keys, longitude first; only the columns with the position");
        CHECK(has("$GX,5,-40.0000000,30.0003000,1.0"), "the positioning service's fix");
        CHECK(has("aCurrentStatus 30.0003, -39.9997, aPreviousStatus 30.0001, -39.9999"), "no keys, latitude first");
        CHECK(has("setReportLocation\" alt: 99 long: -39999886"), "whole numbers");
        CHECK(has("lat: 300002000 speed: 3"), "whole numbers, latitude");
        CHECK(!has("Anna") && !has("1555010999") && has("CBAP") && has("<removed>"), "other sources: no text");
        CHECK(has("btsvc_main[77]:"), "a journal line's program stays");
        CHECK(has("BSS mac-") && has("ssid='wifi-1'"), "the journal");
        CHECK(has("/net/connman/service/wifi_mac-") && has("_wifi-1_managed_psk"), "the name in hex is the same one");
        CHECK(has("NOM_RUE(624) = street-1 ") && has("setStreetName(const QString&) \"street-1\""), "a street as bytes");
        CHECK(has("12.5,245,0,30.00020000,0.5,-39.99988646,1.5,99.5,"), "latitude and longitude with a number in between");
        CHECK(has("12.5,194,0,10.500100,20.250100,1,2,3") && !has("12.5,999"), "a sensor's stay, unknown ones go");
        CHECK(has("Navigation"), "the name of a part of Android Auto");
        CHECK(has("value vin-1"), "VIN");
        CHECK(!has("Blue House") && !has("VF3") && !has("426c75"), "nothing real");
    }
    /* damaged and cut off */
    size_t whole = dlt_len;
    memmove(dlt + 7, dlt, dlt_len);
    memcpy(dlt, "garbage", 7);
    dlt_len = whole + 7 - 5;
    run(100);
    CHECK(has("POSITION   +30.000000") && !has("vin-1"), "goes on after garbage, drops what is cut off");
}

static void test_text(void)
{
    struct logfilter *f = logfilter_new();
    enum logfilter_kind app = LOGFILTER_APP, json = LOGFILTER_JSON;

    /* positions */
    IS(app, "Latitude: 0.000000, Longitude: 0.000000", "Latitude: 0.000000, Longitude: 0.000000");
    IS(app, "Latitude: 10.500000, Longitude: 20.250000", "Latitude: 30.000000, Longitude: -40.000000");
    IS(app, "longitude_position:20.250000,latitude_position:10.501000,altitude_position:-9,country:Xland,postal_code:,city:Exampleton,"
            "street:Long Lane,number:12,intersection:",
       "longitude_position:-40.000000,latitude_position:30.001000,altitude_position:-9,country:region-1,postal_code:,city:city-1,"
            "street:street-1,number:house-1,intersection:");
    IS(app, "mLatitude  999.5 , mLongitude  10", "mLatitude  999.5 , mLongitude  <position>");
    IS(app, "N 10.5000, E 20.2500", "N 30.0000, E -40.0000");
    IS(app, "wgs84CoordinateLat=10501000, wgs84CoordinateLon=99", "wgs84CoordinateLat=30001000, wgs84CoordinateLon=<position>");
    IS(app, "$GPRMC,1,A,1030.0,N,02015.0,E", "$GPRMC,<position>");
    IS(app, "azimuth: 120, elevation: 45, snr: 30", "azimuth: <left out>, elevation: <left out>, snr: 30");

    /* names: the same one everywhere, however it is written */
    IS(json, "{\"t\":5,\"type\":\"turn\",\"road\":\"Long Lane\",\"side\":2}", "{\"t\":5,\"type\":\"turn\",\"road\":\"street-1\",\"side\":2}");
    IS(json, "{\"road\":\"\",\"side\":2}", "{\"road\":\"\",\"side\":2}");
    IS(json, "{\"road\":\"Say \\\"Hi\\\" Road\"}", "{\"road\":\"street-2\"}");
    IS(app, "event 4 side 2 \"Long Lane\" lanes \"\"", "event 4 side 2 \"street-1\" lanes \"\"");
    IS(app, "setStreetName(const QString&) \"\\u017Babia\"", "setStreetName(const QString&) \"street-3\"");
    IS(app, "streetName=\"\xC5\xBB\x61\x62ia\"", "streetName=\"street-3\"");
    IS(app, "going to Long Lane now, not Long Lanes", "going to street-1 now, not Long Lanes");

    /* numbers and addresses */
    IS(app, "peer 02:AA:BB:CC:DD:0E, 02aabbccdd0e and 00:00:00:00:00:00", "peer mac-1, mac-1 and 00:00:00:00:00:00");
    IS(app, "Addr: 0x02 0xaa 0xbb 0xcc 0xdd 0x0e, 02.aa.bb.cc.dd.0e, 0x01 0x02 0x03 0x04", "Addr: mac-1, mac-1, 0x01 0x02 0x03 0x04");
    IS(app, "bluetooth_02aabbccdd0e_02aabbccdd0f", "bluetooth_mac-1_mac-2");
    IS(app, "call +1555010999 and +1555010999", "call phone-1 and phone-1");
    IS(app, "phoneNumber:  \"0555010999\"", "phoneNumber:  \"phone-2\"");
    IS(app, "VIN VF3ABCDEF12345678, then VF3ABCDEF12345679", "VIN vin-1, then vin-2");
    IS(app, "192.168.1.5 to 203.0.113.9:443, firmware 44.06.44.22", "192.168.1.5 to ip-1:443, firmware 44.06.44.22");
    IS(app, "addr fe80::aa:bbff:fecc:dd0e/64, a CFoo::bar(x)", "addr ip-2/64, a CFoo::bar(x)");
    IS(app, "mail a.b@example.com, unit wifi@1.service", "mail email-1, unit wifi@1.service");
    IS(app, "GET https://example.com/?u=anna done", "GET url-1 done");
    IS(app, "psk=topsecret, password: \"hush hush\", psk ok", "psk=<secret>, password: <secret>, psk ok");

    IS(app, "Skipping disconnect of 4c6f6e67204c616e65_managed_psk", "Skipping disconnect of street-1_managed_psk");
    IS(app, "path \"/net/connman/service/ethernet_02aabbccdd0e_cable\"", "path \"/net/connman/service/ethernet_mac-1_cable\"");
    IS(app, "\"a.Position.Latitude\": 10.5001, \"a.City\": \"Exampleton\"", "\"a.Position.Latitude\": 30.0001, \"a.City\": \"city-1\"");

    /* what has to stay */
    IS(app, "name: \"Navigation\", then Navigation started", "name: \"name-1\", then Navigation started");
    IS(app, "SerialNumber=3", "SerialNumber=3");
    IS(app, "cluster: t=354030 pop-up open at 990 m: event 4", "cluster: t=354030 pop-up open at 990 m: event 4");
    IS(LOGFILTER_KERNEL, "[   10.500000] usb 1-1: new high-speed USB device number 5",
       "[   10.500000] usb 1-1: new high-speed USB device number 5");
    IS(LOGFILTER_KERNEL, "[   10.5] usb 1-1: SerialNumber: 9XYZ12AB", "[   10.5] usb 1-1: SerialNumber: serial-1");
    IS(LOGFILTER_KERNEL, "     42 6c 75 65 20 48  Blue H", "     <dump>");
    IS(LOGFILTER_KERNEL, "Node 0 12 34 56 78 90", "Node 0 12 34 56 78 90");

    /* journalctl */
    IS(LOGFILTER_JOURNAL, "Dec 29 15:07:35 imx6x-std connmand[12]: up 02:aa:bb:cc:dd:0e", "Dec 29 15:07:35 imx6x-std connmand[12]: up mac-1");
    IS(LOGFILTER_JOURNAL, "Dec 29 15:07:35 imx6x-std btsvc_main[12]: contact Anna", "Dec 29 15:07:35 imx6x-std btsvc_main[12]: <removed>");
    IS(LOGFILTER_JOURNAL, "Anna", "<removed>");
    /* networks in '', the second only seen here and with a ' of its own; the short last line of a dump */
    IS(LOGFILTER_JOURNAL, "Jan  1 10:00:00 imx6x-std wpa_supplicant[12]: 1.2: BSS: Add new id 0 SSID 'Acme-3021' freq 2412",
       "Jan  1 10:00:00 imx6x-std wpa_supplicant[12]: 1.2: BSS: Add new id 0 SSID 'wifi-1' freq 2412");
    IS(LOGFILTER_JOURNAL, "Jan  1 10:00:00 imx6x-std wpa_supplicant[12]: selected ssid='Bob's 'old' phone' wpa_ie_len=22",
       "Jan  1 10:00:00 imx6x-std wpa_supplicant[12]: selected ssid='wifi-2' wpa_ie_len=22");
    IS(LOGFILTER_JOURNAL, "Jan  1 10:00:00 imx6x-std wpa_supplicant[12]: SSID 'Bob's 'old' phone'",
       "Jan  1 10:00:00 imx6x-std wpa_supplicant[12]: SSID 'wifi-2'");
    IS(LOGFILTER_JOURNAL, "Jan  1 10:00:00 imx6x-std wpa_supplicant[12]: 30 31             01",
       "Jan  1 10:00:00 imx6x-std wpa_supplicant[12]: <dump>");
    IS(LOGFILTER_JOURNAL, "Jan  1 10:00:00 imx6x-std connmand[12]: 30 31 of 75", "Jan  1 10:00:00 imx6x-std connmand[12]: 30 31 of 75");
    IS(LOGFILTER_APP, "  SSID=Acme Car # the hotspot (ours)", "  SSID=wifi-3 # the hotspot (ours)");
    IS(LOGFILTER_APP, "  | Jan  1 10:00:00 Old-Router-7 dnsmasq[12]: started", "  | Jan  1 10:00:00 host-1 dnsmasq[12]: started");
    IS(LOGFILTER_APP, "  | Jan  1 10:00:00 imx6x-std dnsmasq[12]: started", "  | Jan  1 10:00:00 imx6x-std dnsmasq[12]: started");
    IS(LOGFILTER_APP, "  | a short line", "  | a short line");
    /* the name the router gave the NAC */
    IS(LOGFILTER_JOURNAL, "Jan  1 10:00:00 Acme-R1-srv connmand[12]: Setting hostname to Acme-R1-srv",
       "Jan  1 10:00:00 host-2 connmand[12]: Setting hostname to host-2");
    IS(LOGFILTER_JOURNAL, "Jan  1 10:00:00 Acme-R1-srv btsvc_main[12]: x", "Jan  1 10:00:00 host-2 btsvc_main[12]: <removed>");
    IS(LOGFILTER_KERNEL, "the host Acme-R1-srv is up", "the host host-2 is up");
    IS(LOGFILTER_JOURNAL, "Jan  1 10:00:00 imx6x-std connmand[12]: hostname to <imx6x-std>.",
       "Jan  1 10:00:00 imx6x-std connmand[12]: hostname to <imx6x-std>.");

    /* the speed limits' log; a road with a comma */
    IS(LOGFILTER_SPEEDLIMIT, "5,10.500100,20.250000,1,13.0,90,1,50,3.0,Long Lane,50,20,map,50,ours",
       "5,30.000100,-40.000000,1,13.0,90,1,50,3.0,street-1,50,20,map,50,ours");
    IS(LOGFILTER_SPEEDLIMIT, "5,10.500100,20.250000,1,13.0,90,1,50,3.0,A, B,50,20,map,50,ours",
       "5,30.000100,-40.000000,1,13.0,90,1,50,3.0,street-4,50,20,map,50,ours");
    IS(LOGFILTER_SPEEDLIMIT, "5,10.5001", "<removed>");
    logfilter_free(f);
}

/* Any bytes: no crash, no endless loop */
static void test_noise(void)
{
    struct logfilter *f = logfilter_new();
    static const char some[] = "\"\\'$G+-.,:=0159afNEwifi_latPOSITION \x80\xff";
    char line[200];
    size_t len;
    srand(1);
    for (int i = 0; i < 100000; i++) {
        size_t n = (size_t)rand() % sizeof line;
        for (size_t k = 0; k < n; k++)
            line[k] = rand() % 4 ? some[(size_t)rand() % (sizeof some - 1)] : (char)rand();
        char *exact = malloc(n + 1);
        memcpy(exact, line, n);
        CHECK(logfilter_text(f, (enum logfilter_kind)(i % 5), exact, n, &len) != NULL, "noise");
        free(exact);
    }
    logfilter_free(f);
}

int main(void)
{
    test_dlt();
    test_text();
    test_noise();
    if (failures)
        printf("logfilter: %d failures\n", failures);
    else
        printf("logfilter: all tests passed\n");
    return failures != 0;
}

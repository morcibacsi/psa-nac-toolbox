/*
 * nac-diagsvc payload/marshalling helpers, split out so the unit test can
 * exercise them without the D-Bus plumbing. See diagsvc.c.
 */
#include "diagsvc_build.h"
#include "../../common/wire.h"

#include <string.h>

int diagsvc_build_ay(unsigned fctid, unsigned block,
                     const unsigned char *data, size_t data_len,
                     unsigned char *out, size_t cap, size_t *out_len)
{
    size_t need = 4 + 2 + data_len;
    if (need > cap)
        return -1;
    out[0] = (unsigned char)(fctid >> 24);
    out[1] = (unsigned char)(fctid >> 16);
    out[2] = (unsigned char)(fctid >> 8);
    out[3] = (unsigned char)fctid;
    out[4] = (unsigned char)(block >> 8);
    out[5] = (unsigned char)block;
    if (data_len)
        memcpy(out + 6, data, data_len);
    *out_len = need;
    return 0;
}

void diagsvc_marshal_variant_ay(struct dbus_buffer *body,
                                const unsigned char *ay, size_t n)
{
    dbus_put_signature(body, "ay"); /* the variant's contained type */
    dbus_put_bytes(body, ay, n);    /* u32 length (padded to 4) + the bytes */
}

int diagsvc_parse_variant_ay(struct rd *body,
                             unsigned char *out, size_t cap, size_t *n)
{
    unsigned slen = dbus_byte(body);
    for (unsigned k = 0; k < slen; k++)
        dbus_byte(body); /* skip the contained-type signature */
    dbus_byte(body);     /* its trailing nul */
    size_t count = 0;
    const unsigned char *p = dbus_bytes(body, &count);
    if (body->bad || !p || count > cap)
        return -1;
    if (count)
        memcpy(out, p, count);
    *n = count;
    return 0;
}

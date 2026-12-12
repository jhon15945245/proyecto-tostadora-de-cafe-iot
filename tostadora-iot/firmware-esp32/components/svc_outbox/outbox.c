#include <stdio.h>
#include <string.h>
#include <strings.h>
#include <ctype.h>
#include <dirent.h>
#include "svc_outbox.h"

#define LINE_MAX_LEN 200

bool outbox_file_seq(const char *name, uint32_t *first_seq)
{
    if (!name || strlen(name) != 12) {
        return false;
    }
    if (name[0] != 'S' && name[0] != 's') {
        return false;
    }
    uint32_t v = 0;
    for (int i = 1; i <= 7; i++) {
        if (!isdigit((unsigned char)name[i])) {
            return false;
        }
        v = v * 10 + (uint32_t)(name[i] - '0');
    }
    if (name[8] != '.' || strcasecmp(&name[9], "csv") != 0) {
        return false;
    }
    *first_seq = v;
    return true;
}

bool outbox_parse_line(const char *line, outbox_row_t *r)
{
    if (!line || line[0] < '0' || line[0] > '9') {
        return false;   /* encabezado u otra cosa */
    }
    unsigned long seq, ts, t_s;
    float temp, setp;
    unsigned heat, est, prox, fan;
    char perfil[17] = "";
    const int n = sscanf(line, "%lu,%lu,%lu,%f,%f,%u,%u,%u,%u,%16[^\r\n]",
                         &seq, &ts, &t_s, &temp, &setp, &heat, &est, &prox, &fan, perfil);
    if (n < 9) {
        return false;
    }
    r->seq = (uint32_t)seq;
    r->ts = (uint32_t)ts;
    r->t_s = (uint32_t)t_s;
    r->temp_c = temp;
    r->setpoint_c = setp;
    r->heat_pct = heat;
    r->estado = est;
    r->prox = prox;
    r->fan_rpm = fan;
    strncpy(r->perfil, perfil, sizeof(r->perfil) - 1);
    r->perfil[sizeof(r->perfil) - 1] = '\0';
    return true;
}

int outbox_format_json(const outbox_row_t *r, const char *device_id, char *out, size_t n)
{
    char perfil[17];
    size_t i = 0;
    for (; r->perfil[i] && i < sizeof(perfil) - 1; i++) {
        const unsigned char ch = (unsigned char)r->perfil[i];
        perfil[i] = (ch < 32 || ch == '"' || ch == '\\') ? '_' : (char)ch;
    }
    perfil[i] = '\0';
    const int w = snprintf(out, n,
        "{\"v\":1,\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%lu,\"t_s\":%lu,"
        "\"temp_c\":%.1f,\"setpoint_c\":%.1f,\"heat_pct\":%u,\"estado\":%u,"
        "\"prox\":%u,\"fan_rpm\":%u,\"perfil\":\"%s\"}",
        device_id, (unsigned long)r->seq, (unsigned long)r->ts, (unsigned long)r->t_s,
        (double)r->temp_c, (double)r->setpoint_c, r->heat_pct, r->estado, r->prox, r->fan_rpm, perfil);
    return (w < 0 || (size_t)w >= n) ? -1 : w;
}

/* ---- lectura de lineas ---- */
typedef enum { RL_EOF, RL_LINE, RL_PARTIAL, RL_GARBAGE } read_status_t;

static read_status_t read_line(FILE *f, char *buf, size_t n)
{
    if (!fgets(buf, (int)n, f)) {
        return RL_EOF;
    }
    const size_t len = strlen(buf);
    if (len > 0 && buf[len - 1] == '\n') {
        return RL_LINE;
    }
    if (feof(f)) {
        return RL_PARTIAL;          /* linea sin terminar al final del archivo */
    }
    int ch;                          /* linea demasiado larga: se descarta hasta el fin de linea */
    while ((ch = fgetc(f)) != EOF && ch != '\n') {
    }
    return RL_GARBAGE;
}

static const char *base_name(const char *path)
{
    const char *s = strrchr(path, '/');
    return s ? s + 1 : path;
}

/* Siguiente archivo con first_seq mayor que el actual. */
static bool next_file(const char *dir, const outbox_cursor_t *c, outbox_cursor_t *out)
{
    uint32_t cur_seq;
    if (!outbox_file_seq(base_name(c->path), &cur_seq)) {
        return false;
    }
    DIR *d = opendir(dir);
    if (!d) {
        return false;
    }
    bool found = false;
    uint32_t best = 0;
    char best_name[16] = "";
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        uint32_t s;
        if (outbox_file_seq(de->d_name, &s) && s > cur_seq && (!found || s < best)) {
            found = true;
            best = s;
            strncpy(best_name, de->d_name, sizeof(best_name) - 1);
            best_name[sizeof(best_name) - 1] = '\0';
        }
    }
    closedir(d);
    if (!found) {
        return false;
    }
    snprintf(out->path, sizeof(out->path), "%s/%s", dir, best_name);
    out->offset = 0;
    out->valid = true;
    return true;
}

bool outbox_locate(const char *dir, uint32_t acked, outbox_cursor_t *c)
{
    DIR *d = opendir(dir);
    if (!d) {
        return false;
    }
    bool have_le = false, have_min = false;
    uint32_t le_seq = 0, min_seq = 0;
    char le_name[16] = "", min_name[16] = "";
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        uint32_t s;
        if (!outbox_file_seq(de->d_name, &s)) {
            continue;
        }
        if (!have_min || s < min_seq) {
            have_min = true;
            min_seq = s;
            strncpy(min_name, de->d_name, sizeof(min_name) - 1);
            min_name[sizeof(min_name) - 1] = '\0';
        }
        if (s <= acked + 1 && (!have_le || s > le_seq)) {
            have_le = true;
            le_seq = s;
            strncpy(le_name, de->d_name, sizeof(le_name) - 1);
            le_name[sizeof(le_name) - 1] = '\0';
        }
    }
    closedir(d);
    if (!have_min) {
        return false;
    }
    snprintf(c->path, sizeof(c->path), "%s/%s", dir, have_le ? le_name : min_name);

    FILE *f = fopen(c->path, "r");
    if (!f) {
        return false;
    }
    char line[LINE_MAX_LEN];
    for (;;) {
        const long pos = ftell(f);
        const read_status_t st = read_line(f, line, sizeof(line));
        if (st == RL_EOF || st == RL_PARTIAL) {
            c->offset = pos;
            break;
        }
        outbox_row_t r;
        if (st == RL_LINE && outbox_parse_line(line, &r) && r.seq > acked) {
            c->offset = pos;
            break;
        }
    }
    fclose(f);
    c->valid = true;
    return true;
}

outbox_result_t outbox_peek(const char *dir, const outbox_cursor_t *c,
                            outbox_row_t *row, outbox_cursor_t *next)
{
    FILE *f = fopen(c->path, "r");
    if (!f) {
        return OB_ERROR;
    }
    if (fseek(f, c->offset, SEEK_SET) != 0) {
        fclose(f);
        return OB_ERROR;
    }
    char line[LINE_MAX_LEN];
    const read_status_t st = read_line(f, line, sizeof(line));
    const long after = ftell(f);
    fclose(f);

    switch (st) {
    case RL_EOF:
    case RL_PARTIAL:
        /* Si ya existe un archivo posterior, este ya no recibira mas filas. */
        return next_file(dir, c, next) ? OB_SKIP : OB_NONE;
    case RL_GARBAGE:
        *next = *c;
        next->offset = after;
        return OB_SKIP;
    case RL_LINE:
    default:
        *next = *c;
        next->offset = after;
        return outbox_parse_line(line, row) ? OB_ROW : OB_SKIP;
    }
}

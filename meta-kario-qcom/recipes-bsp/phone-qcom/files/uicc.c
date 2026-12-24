// phone-qcom-uicc: the SIM's logical channels for phone-telephonyd, through
// the modem's UIM service: kario's "board's SIM channel program" (kario's
// 30-nfc.md §6.2, telephonyd/src/uicc_link.hpp), which phone-nfcd's reader
// SIM1 uses. ModemManager has no interface for them and the 6T's modem no
// AT port. QMI's Open Logical Channel (0x0042), Send APDU (0x003B) and
// Logical Channel (0x003F, to close one), Get File Attributes (0x0024) and
// Read Record (0x0021) go through qmi-proxy, as ModemManager's own requests
// do, so the modem keeps one owner.
//
//	phone-qcom-uicc [--socket PATH] [--proxy NAME] [--slot N] [qrtr://<node>]
//
// It serves the socket systemd hands it (phone-qcom-uicc.socket) or the one
// --socket names. A request a line, answered in the order they came, a line
// each, bytes in hex:
//
//	open <aid>                 ok <channel> <select>
//	transmit <channel> <apdu>  ok <answer>
//	close <channel>            ok
//	dir                        ok [<record> ...]
//	any of them                err noapplet|full|closed|nocard|nofile|failed [<text>]
//	any other line             err failed unknown request
//
// select is the applet's answer to the SELECT and answer the card's, each
// ending in the card's status word. dir is EF_DIR ('2F00' under the MF),
// its first MAX_RECORDS records in their order, read in the card's own
// session on the slot (no channel, nothing written), answered within
// DIR_SECONDS; nofile: the card has no EF_DIR. A line longer than MAX_LINE
// ends the connection; any other line it does not know is refused and the
// connection stays. Channels and dir use the slot of the SIM's primary
// provisioning session (the card ModemManager uses, which uim-select
// opens), else --slot (1). One client of the UIM service is
// taken at the first request and kept while any connection is open, as
// channels may belong to the client that opened them; a connection's
// channels are closed on the card as it ends. With no connection left the
// client is released, and a program systemd started exits (systemd starts
// it again for the next connection). qmi-proxy going ends every connection:
// their channels went with it. --proxy names the proxy's abstract socket
// (qmi-proxy), tests/uicc-test.py's fake's.
//
//	phone-qcom-uicc --probe <aid> [<apdu> ...] [--proxy NAME] [--slot N] [qrtr://<node>]
//	phone-qcom-uicc --probe-dir [--proxy NAME] [--slot N] [qrtr://<node>]
//
// The tester's (kario's 45-6t-checklist.md §14.81): one connection as
// telephonyd's, through the same code. It opens a channel to aid, sends
// each APDU on it (its class byte given the channel, as telephonyd does),
// closes it, prints each request and answer, and exits 0 when the channel
// opened. --probe-dir asks dir alone, prints the request and the answer
// (the records), and exits 0 when EF_DIR read.
#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include <gio/gio.h>
#include <libqmi-glib.h>

// telephonyd's longest line (uicc_link.hpp kMaxLine).
#define MAX_LINE 1024
// Seconds the modem has for a request.
#define TIMEOUT 10
// dir's records at most, and a record's bytes (uicc_link.hpp kMaxRecords,
// kMaxRecord); its seconds from the line to the answer, telephonyd waiting
// 10 (kAnswer).
#define MAX_RECORDS 16
#define MAX_RECORD 255
#define DIR_SECONDS 9
// EF_DIR, and QMI's path to it: the MF ('3F00'), low byte first.
#define EF_DIR 0x2F00
static const guint8 mf_path[] = {0x00, 0x3F};

// The card's own session (its MF's files, no application) on slots 1 to 5.
static const QmiUimSessionType card_sessions[] = {QMI_UIM_SESSION_TYPE_CARD_SLOT_1, QMI_UIM_SESSION_TYPE_CARD_SLOT_2,
                                                  QMI_UIM_SESSION_TYPE_CARD_SLOT_3, QMI_UIM_SESSION_TYPE_CARD_SLOT_4,
                                                  QMI_UIM_SESSION_TYPE_CARD_SLOT_5};

typedef struct {
    guint8 slot, number;
} Channel;

typedef struct {
    GSocketConnection *sc;
    GDataInputStream *in;
    GQueue lines;
    // A request (or a channel's closing) is at the modem or waits for the
    // client: the next waits.
    gboolean busy;
    // When the request at hand was taken (g_get_monotonic_time).
    gint64 taken;
    GArray *channels;
    gboolean ended;
} Conn;

// What a request carries from one answer of the modem's to the next.
typedef struct {
    Conn *c;
    GArray *aid;
    guint8 slot, channel;
    gchar *why;
    // dir: EF_DIR's record size and count, the next record to read, and
    // the answer so far ("ok" and the records read).
    guint16 size, count, next;
    GString *records;
} Ask;

static struct {
    GMainLoop *loop;
    GSocketService *service;
    GFile *file;
    gchar *proxy;
    guint8 slot;
    // Started by systemd, or --probe: it exits once no connection is left.
    gboolean once;
    enum { NONE, OPENING, READY, RELEASING } state;
    QmiDevice *device;
    QmiClientUim *uim;
    gulong removed_id;
    GList *conns;
    // Connections whose request waits for the client, with the request.
    GList *waiting;
} g = {.slot = 1};

static void process(Conn *c);
static void maybe_release(void);
static void request(Conn *c, gchar *line);

static void say(Conn *c, const char *fmt, ...) G_GNUC_PRINTF(2, 3);
static void say(Conn *c, const char *fmt, ...) {
    if (c->ended) return;
    va_list ap;
    va_start(ap, fmt);
    g_autofree gchar *s = g_strdup_vprintf(fmt, ap);
    va_end(ap);
    g_autofree gchar *line = g_strconcat(s, "\n", NULL);
    g_output_stream_write_all(g_io_stream_get_output_stream(G_IO_STREAM(c->sc)), line, strlen(line), NULL, NULL, NULL);
}

static gchar *hex(const guint8 *b, gsize n) {
    gchar *s = g_malloc(2 * n + 1);
    for (gsize i = 0; i < n; i++) sprintf(s + 2 * i, "%02x", b[i]);
    s[2 * n] = 0;
    return s;
}

// The bytes s holds in hex, min to max of them; NULL unless it is that.
static GArray *unhex(const char *s, gsize min, gsize max) {
    gsize n = strlen(s);
    if (n % 2 || n / 2 < min || n / 2 > max) return NULL;
    GArray *a = g_array_sized_new(FALSE, FALSE, 1, n / 2);
    for (gsize i = 0; i < n; i += 2) {
        int hi = g_ascii_xdigit_value(s[i]), lo = g_ascii_xdigit_value(s[i + 1]);
        if (hi < 0 || lo < 0) {
            g_array_unref(a);
            return NULL;
        }
        guint8 b = (guint8)(hi << 4 | lo);
        g_array_append_val(a, b);
    }
    return a;
}

// A channel's number: 1 to 19 (ISO 7816-4 §5.4.1).
static gboolean number(const char *s, guint8 *n) {
    char *end = NULL;
    long v = strtol(s, &end, 10);
    if (!*s || *end || v < 1 || v > 19) return FALSE;
    *n = (guint8)v;
    return TRUE;
}

static Channel *find(Conn *c, guint8 n) {
    for (guint i = 0; i < c->channels->len; i++)
        if (g_array_index(c->channels, Channel, i).number == n) return &g_array_index(c->channels, Channel, i);
    return NULL;
}

static Ask *ask(Conn *c) {
    Ask *a = g_new0(Ask, 1);
    a->c = c;
    return a;
}

static void ask_free(Ask *a) {
    if (a->aid) g_array_unref(a->aid);
    if (a->records) g_string_free(a->records, TRUE);
    g_free(a->why);
    g_free(a);
}

static void conn_free(Conn *c) {
    g.conns = g_list_remove(g.conns, c);
    g_queue_clear_full(&c->lines, g_free);
    g_array_unref(c->channels);
    g_object_unref(c->in);
    g_io_stream_close(G_IO_STREAM(c->sc), NULL, NULL);
    g_object_unref(c->sc);
    g_free(c);
    maybe_release();
}

static void done(Conn *c) {
    c->busy = FALSE;
    process(c);
}

static void close_ready(QmiClientUim *uim, GAsyncResult *res, Conn *c) {
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimLogicalChannelOutput) out = qmi_client_uim_logical_channel_finish(uim, res, &e);
    if (!out || !qmi_message_uim_logical_channel_output_get_result(out, &e))
        g_printerr("phone-qcom-uicc: closing a channel: %s\n", e->message);
    done(c);
}

static void close_channel(Conn *c, Channel ch) {
    g_autoptr(QmiMessageUimLogicalChannelInput) in = qmi_message_uim_logical_channel_input_new();
    qmi_message_uim_logical_channel_input_set_slot(in, ch.slot, NULL);
    qmi_message_uim_logical_channel_input_set_channel_id(in, ch.number, NULL);
    c->busy = TRUE;
    qmi_client_uim_logical_channel(g.uim, in, TIMEOUT, NULL, (GAsyncReadyCallback)close_ready, c);
}

// The card status's cards, by slot from 1, and in *slot that of the
// primary provisioning session, else --slot's; NULL when it does not read.
static GArray *cards_of(QmiMessageUimGetCardStatusOutput *out, guint8 *slot) {
    guint16 gw = 0xFFFF;
    GArray *cards = NULL;
    if (!out || !qmi_message_uim_get_card_status_output_get_result(out, NULL) ||
        !qmi_message_uim_get_card_status_output_get_card_status(out, &gw, NULL, NULL, NULL, &cards, NULL))
        return NULL;
    *slot = gw != 0xFFFF ? (guint8)(((gw >> 8) & 0xFF) + 1) : g.slot;
    return cards;
}

static gboolean card_in(GArray *cards, guint8 slot) {
    return slot >= 1 && slot <= cards->len &&
           g_array_index(cards, QmiMessageUimGetCardStatusOutputCardStatusCardsElement, slot - 1).card_state == QMI_UIM_CARD_STATE_PRESENT;
}

// The card in slot was taken out: the connection's channels on it went
// with it.
static void card_gone(Conn *c, guint8 slot) {
    for (guint i = c->channels->len; i-- > 0;)
        if (g_array_index(c->channels, Channel, i).slot == slot) g_array_remove_index(c->channels, i);
    say(c, "err nocard");
}

static void open_ready(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimOpenLogicalChannelOutput) out = qmi_client_uim_open_logical_channel_finish(uim, res, &e);
    guint8 sw1 = 0x90, sw2 = 0x00, n = 0;
    gboolean sw = out && qmi_message_uim_open_logical_channel_output_get_card_result(out, &sw1, &sw2, NULL);
    guint16 w = (guint16)(sw1 << 8 | sw2);
    GArray *select = NULL;
    if (!out || !qmi_message_uim_open_logical_channel_output_get_result(out, &e)) {
        if ((sw && w == 0x6A82) || g_error_matches(e, QMI_PROTOCOL_ERROR, QMI_PROTOCOL_ERROR_SIM_FILE_NOT_FOUND)) say(c, "err noapplet");
        else if ((sw && (w == 0x6A81 || w == 0x6881 || w == 0x6A84)) ||
                 g_error_matches(e, QMI_PROTOCOL_ERROR, QMI_PROTOCOL_ERROR_INSUFFICIENT_RESOURCES))
            say(c, "err full");
        else if (sw) say(c, "err failed %s (the card: %04X)", e->message, w);
        else say(c, "err failed %s", e->message);
    } else if (!qmi_message_uim_open_logical_channel_output_get_channel_id(out, &n, NULL) || n < 1 || n > 19 || find(c, n)) {
        say(c, "err failed the modem gave no channel");
    } else {
        Channel ch = {.slot = a->slot, .number = n};
        g_array_append_val(c->channels, ch);
        qmi_message_uim_open_logical_channel_output_get_select_response(out, &select, NULL);
        GByteArray *b = g_byte_array_new();
        if (select) g_byte_array_append(b, (const guint8 *)select->data, select->len);
        g_byte_array_append(b, &sw1, 1);
        g_byte_array_append(b, &sw2, 1);
        g_autofree gchar *h = hex(b->data, b->len);
        g_byte_array_unref(b);
        say(c, "ok %u %s", n, h);
    }
    ask_free(a);
    done(c);
}

static void status_for_open(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimGetCardStatusOutput) out = qmi_client_uim_get_card_status_finish(uim, res, &e);
    GArray *cards = cards_of(out, &a->slot);
    if (!cards || !g.uim) {
        say(c, "err failed the card's status: %s", e ? e->message : g.uim ? "it does not read" : "no client");
    } else if (!card_in(cards, a->slot)) {
        say(c, "err nocard");
    } else {
        g_autoptr(QmiMessageUimOpenLogicalChannelInput) in = qmi_message_uim_open_logical_channel_input_new();
        qmi_message_uim_open_logical_channel_input_set_slot(in, a->slot, NULL);
        qmi_message_uim_open_logical_channel_input_set_aid(in, a->aid, NULL);
        qmi_message_uim_open_logical_channel_input_set_file_control_information(in, QMI_UIM_FILE_CONTROL_INFORMATION_FCI, NULL);
        qmi_client_uim_open_logical_channel(g.uim, in, TIMEOUT, NULL, (GAsyncReadyCallback)open_ready, a);
        return;
    }
    ask_free(a);
    done(c);
}

// An APDU the modem refused: on a card taken out, the slot's channels
// went with it.
static void status_after_apdu(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(QmiMessageUimGetCardStatusOutput) out = qmi_client_uim_get_card_status_finish(uim, res, NULL);
    guint8 slot = 0;
    Channel *ch = find(c, a->channel);
    GArray *cards = cards_of(out, &slot);
    if (cards && ch && !card_in(cards, ch->slot)) {
        card_gone(c, ch->slot);
    } else {
        say(c, "err failed %s", a->why);
    }
    ask_free(a);
    done(c);
}

static void apdu_ready(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimSendApduOutput) out = qmi_client_uim_send_apdu_finish(uim, res, &e);
    GArray *answer = NULL;
    if (out && qmi_message_uim_send_apdu_output_get_result(out, &e) && qmi_message_uim_send_apdu_output_get_apdu_response(out, &answer, &e) &&
        answer->len >= 2) {
        g_autofree gchar *h = hex((const guint8 *)answer->data, answer->len);
        say(c, "ok %s", h);
    } else if (g.uim) {
        a->why = g_strdup(e ? e->message : "the card's answer has no status word");
        qmi_client_uim_get_card_status(g.uim, NULL, TIMEOUT, NULL, (GAsyncReadyCallback)status_after_apdu, a);
        return;
    } else {
        say(c, "err failed %s", e ? e->message : "no client");
    }
    ask_free(a);
    done(c);
}

// Whole seconds left of dir's DIR_SECONDS, a QMI timeout never running
// past them; 0 when none are.
static guint dir_left(Conn *c) {
    gint64 us = c->taken + DIR_SECONDS * G_USEC_PER_SEC - g_get_monotonic_time();
    return us > 0 ? (guint)(us / G_USEC_PER_SEC) : 0;
}

static void dir_next(Ask *a);

static void status_after_dir(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(QmiMessageUimGetCardStatusOutput) out = qmi_client_uim_get_card_status_finish(uim, res, NULL);
    guint8 slot = 0;
    GArray *cards = cards_of(out, &slot);
    if (cards && !card_in(cards, a->slot)) card_gone(c, a->slot);
    else say(c, "err failed %s", a->why);
    ask_free(a);
    done(c);
}

// A step of dir the modem refused: no EF_DIR (QMI's SimFileNotFound, or
// the card's 6A82), else the modem's words, or nocard when the card went.
static void dir_refused(Ask *a, GError *e, gboolean sw, guint16 w) {
    Conn *c = a->c;
    guint left = dir_left(c);
    if ((sw && w == 0x6A82) || g_error_matches(e, QMI_PROTOCOL_ERROR, QMI_PROTOCOL_ERROR_SIM_FILE_NOT_FOUND)) {
        say(c, "err nofile");
    } else {
        a->why = sw ? g_strdup_printf("%s (the card: %04X)", e->message, w) : g_strdup(e->message);
        if (g.uim && left) {
            qmi_client_uim_get_card_status(g.uim, NULL, left, NULL, (GAsyncReadyCallback)status_after_dir, a);
            return;
        }
        say(c, "err failed %s", a->why);
    }
    ask_free(a);
    done(c);
}

static void status_for_dir(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimGetCardStatusOutput) out = qmi_client_uim_get_card_status_finish(uim, res, &e);
    GArray *cards = cards_of(out, &a->slot);
    if (!cards || !g.uim) {
        say(c, "err failed the card's status: %s", e ? e->message : g.uim ? "it does not read" : "no client");
    } else if (!card_in(cards, a->slot)) {
        card_gone(c, a->slot);
    } else if ((gsize)a->slot > G_N_ELEMENTS(card_sessions)) {
        say(c, "err failed no card session on slot %u", a->slot);
    } else {
        dir_next(a);
        return;
    }
    ask_free(a);
    done(c);
}

static void attributes_ready(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimGetFileAttributesOutput) out = qmi_client_uim_get_file_attributes_finish(uim, res, &e);
    guint8 sw1 = 0x90, sw2 = 0x00;
    gboolean sw = out && qmi_message_uim_get_file_attributes_output_get_card_result(out, &sw1, &sw2, NULL);
    QmiUimFileType type = QMI_UIM_FILE_TYPE_TRANSPARENT;
    guint16 size = 0, count = 0;
    if (!out || !qmi_message_uim_get_file_attributes_output_get_result(out, &e)) {
        dir_refused(a, e, sw, (guint16)(sw1 << 8 | sw2));
        return;
    }
    if (!qmi_message_uim_get_file_attributes_output_get_file_attributes(out, NULL, NULL, &type, &size, &count, NULL, NULL, NULL, NULL, NULL,
                                                                        NULL, NULL, NULL, NULL, NULL, NULL, &e)) {
        say(c, "err failed EF_DIR's attributes: %s", e->message);
    } else if (type != QMI_UIM_FILE_TYPE_LINEAR_FIXED) {
        const char *t = qmi_uim_file_type_get_string(type);
        say(c, "err failed EF_DIR is not a linear fixed file: %s", t ? t : "of an unknown type");
    } else if (count && (size < 1 || size > MAX_RECORD)) {
        say(c, "err failed EF_DIR's records are %u bytes", size);
    } else {
        a->size = size;
        a->count = MIN(count, MAX_RECORDS);
        a->next = 1;
        a->records = g_string_new("ok");
        dir_next(a);
        return;
    }
    ask_free(a);
    done(c);
}

static void record_ready(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimReadRecordOutput) out = qmi_client_uim_read_record_finish(uim, res, &e);
    guint8 sw1 = 0x90, sw2 = 0x00;
    gboolean sw = out && qmi_message_uim_read_record_output_get_card_result(out, &sw1, &sw2, NULL);
    GArray *record = NULL;
    if (!out || !qmi_message_uim_read_record_output_get_result(out, &e)) {
        dir_refused(a, e, sw, (guint16)(sw1 << 8 | sw2));
        return;
    }
    if (!qmi_message_uim_read_record_output_get_read_result(out, &record, &e)) {
        say(c, "err failed EF_DIR's record %u: %s", a->next, e->message);
    } else if (record->len < 1 || record->len > MAX_RECORD) {
        say(c, "err failed EF_DIR's record %u is %u bytes", a->next, record->len);
    } else {
        g_autofree gchar *h = hex((const guint8 *)record->data, record->len);
        g_string_append_printf(a->records, " %s", h);
        a->next++;
        dir_next(a);
        return;
    }
    ask_free(a);
    done(c);
}

// dir's next question to the modem (the card's status, EF_DIR's
// attributes, each record), or its answer.
static void dir_next(Ask *a) {
    Conn *c = a->c;
    guint left = dir_left(c);
    g_autoptr(GArray) none = g_array_new(FALSE, FALSE, 1);
    g_autoptr(GArray) path = g_array_new(FALSE, FALSE, 1);
    g_array_append_vals(path, mf_path, sizeof mf_path);
    if (a->records && a->next > a->count) {
        say(c, "%s", a->records->str);
    } else if (!g.uim) {
        say(c, "err failed no client");
    } else if (!left) {
        say(c, "err failed EF_DIR took longer than %d s", DIR_SECONDS);
    } else if (!a->slot) {
        qmi_client_uim_get_card_status(g.uim, NULL, left, NULL, (GAsyncReadyCallback)status_for_dir, a);
        return;
    } else if (!a->records) {
        g_autoptr(QmiMessageUimGetFileAttributesInput) in = qmi_message_uim_get_file_attributes_input_new();
        qmi_message_uim_get_file_attributes_input_set_session(in, card_sessions[a->slot - 1], none, NULL);
        qmi_message_uim_get_file_attributes_input_set_file(in, EF_DIR, path, NULL);
        qmi_client_uim_get_file_attributes(g.uim, in, left, NULL, (GAsyncReadyCallback)attributes_ready, a);
        return;
    } else {
        g_autoptr(QmiMessageUimReadRecordInput) in = qmi_message_uim_read_record_input_new();
        qmi_message_uim_read_record_input_set_session(in, card_sessions[a->slot - 1], none, NULL);
        qmi_message_uim_read_record_input_set_file(in, EF_DIR, path, NULL);
        qmi_message_uim_read_record_input_set_record(in, a->next, a->size, NULL);
        qmi_client_uim_read_record(g.uim, in, left, NULL, (GAsyncReadyCallback)record_ready, a);
        return;
    }
    ask_free(a);
    done(c);
}

static void request(Conn *c, gchar *line) {
    g_auto(GStrv) w = g_strsplit(line, " ", 4);
    g_free(line);
    guint n = g_strv_length(w);
    guint8 num = 0;
    if (n == 2 && !strcmp(w[0], "open")) {
        g_autoptr(GArray) aid = unhex(w[1], 5, 16);
        if (!aid) {
            say(c, "err failed the AID: 5 to 16 bytes in hex");
            done(c);
            return;
        }
        Ask *a = ask(c);
        a->aid = g_steal_pointer(&aid);
        qmi_client_uim_get_card_status(g.uim, NULL, TIMEOUT, NULL, (GAsyncReadyCallback)status_for_open, a);
    } else if (n == 3 && !strcmp(w[0], "transmit") && number(w[1], &num)) {
        Channel *ch = find(c, num);
        g_autoptr(GArray) apdu = unhex(w[2], 4, 261);
        if (!ch) {
            say(c, "err closed");
            done(c);
            return;
        }
        if (!apdu) {
            say(c, "err failed the APDU: 4 to 261 bytes in hex");
            done(c);
            return;
        }
        Ask *a = ask(c);
        a->channel = num;
        g_autoptr(QmiMessageUimSendApduInput) in = qmi_message_uim_send_apdu_input_new();
        qmi_message_uim_send_apdu_input_set_slot(in, ch->slot, NULL);
        qmi_message_uim_send_apdu_input_set_channel_id(in, num, NULL);
        qmi_message_uim_send_apdu_input_set_apdu(in, apdu, NULL);
        qmi_client_uim_send_apdu(g.uim, in, TIMEOUT, NULL, (GAsyncReadyCallback)apdu_ready, a);
    } else if (n == 2 && !strcmp(w[0], "close") && number(w[1], &num)) {
        Channel *ch = find(c, num);
        if (!ch) {
            say(c, "err closed");
            done(c);
            return;
        }
        Channel gone = *ch;
        g_array_remove_index(c->channels, (guint)(ch - &g_array_index(c->channels, Channel, 0)));
        say(c, "ok");
        close_channel(c, gone);
    } else if (n == 1 && !strcmp(w[0], "dir")) {
        dir_next(ask(c));
    } else {
        say(c, "err failed unknown request");
        done(c);
    }
}

typedef struct {
    Conn *c;
    gchar *line;
} Waiting;

static void client_failed(const char *why) {
    g_printerr("phone-qcom-uicc: cannot reach the modem's UIM service: %s\n", why);
    g_clear_object(&g.device);
    g.state = NONE;
    GList *waiting = g_steal_pointer(&g.waiting);
    for (GList *l = waiting; l; l = l->next) {
        Waiting *w = l->data;
        say(w->c, "err failed cannot reach the modem: %s", why);
        g_free(w->line);
        done(w->c);
        g_free(w);
    }
    g_list_free(waiting);
}

static void on_removed(QmiDevice *device, gpointer unused) {
    (void)device, (void)unused;
    g_printerr("phone-qcom-uicc: qmi-proxy went, and every channel with it\n");
    g_signal_handler_disconnect(g.device, g.removed_id);
    g_clear_object(&g.uim);
    g_clear_object(&g.device);
    g.state = NONE;
    for (GList *l = g.conns; l; l = l->next) {
        Conn *c = l->data;
        g_array_set_size(c->channels, 0);
        g_socket_shutdown(g_socket_connection_get_socket(c->sc), TRUE, TRUE, NULL);
        c->ended = TRUE;
    }
}

static void allocate_ready(QmiDevice *device, GAsyncResult *res, gpointer unused) {
    (void)unused;
    g_autoptr(GError) e = NULL;
    QmiClient *client = qmi_device_allocate_client_finish(device, res, &e);
    if (!client) {
        client_failed(e->message);
        return;
    }
    g.uim = QMI_CLIENT_UIM(client);
    g.state = READY;
    g.removed_id = g_signal_connect(g.device, QMI_DEVICE_SIGNAL_REMOVED, G_CALLBACK(on_removed), NULL);
    g_printerr("phone-qcom-uicc: the UIM service's client %u through %s\n", qmi_client_get_cid(client), g.proxy);
    GList *waiting = g_steal_pointer(&g.waiting);
    for (GList *l = waiting; l; l = l->next) {
        Waiting *w = l->data;
        request(w->c, w->line);
        g_free(w);
    }
    g_list_free(waiting);
    maybe_release();
}

static void opened(QmiDevice *device, GAsyncResult *res, gpointer unused) {
    (void)unused;
    g_autoptr(GError) e = NULL;
    if (!qmi_device_open_finish(device, res, &e)) {
        client_failed(e->message);
        return;
    }
    qmi_device_allocate_client(device, QMI_SERVICE_UIM, QMI_CID_NONE, TIMEOUT, NULL, (GAsyncReadyCallback)allocate_ready, NULL);
}

static void device_ready(GObject *source, GAsyncResult *res, gpointer unused) {
    (void)unused;
    g_autoptr(GError) e = NULL;
    GObject *o = g_async_initable_new_finish(G_ASYNC_INITABLE(source), res, &e);
    if (!o) {
        client_failed(e->message);
        return;
    }
    g.device = QMI_DEVICE(o);
    qmi_device_open(g.device, QMI_DEVICE_OPEN_FLAGS_PROXY, TIMEOUT, NULL, (GAsyncReadyCallback)opened, NULL);
}

static void take_client(void) {
    if (g.state != NONE) return;
    g.state = OPENING;
    g_async_initable_new_async(QMI_TYPE_DEVICE, G_PRIORITY_DEFAULT, NULL, device_ready, NULL, QMI_DEVICE_FILE, g.file,
                               QMI_DEVICE_NO_FILE_CHECK, TRUE, QMI_DEVICE_PROXY_PATH, g.proxy, NULL);
}

// The next request, or for an ended connection the next channel to close
// on the card, then its end.
static void process(Conn *c) {
    if (c->busy) return;
    if (c->ended) {
        if (c->channels->len && g.uim) {
            Channel ch = g_array_index(c->channels, Channel, c->channels->len - 1);
            g_array_set_size(c->channels, c->channels->len - 1);
            close_channel(c, ch);
            return;
        }
        conn_free(c);
        return;
    }
    gchar *line = g_queue_pop_head(&c->lines);
    if (!line) return;
    c->busy = TRUE;
    c->taken = g_get_monotonic_time();
    if (g.state == READY) {
        request(c, line);
        return;
    }
    Waiting *w = g_new0(Waiting, 1);
    w->c = c;
    w->line = line;
    g.waiting = g_list_append(g.waiting, w);
    take_client();
}

static void released(QmiDevice *device, GAsyncResult *res, gpointer unused) {
    (void)unused;
    g_autoptr(GError) e = NULL;
    if (!qmi_device_release_client_finish(device, res, &e)) g_printerr("phone-qcom-uicc: releasing the UIM client: %s\n", e->message);
    qmi_device_close_async(device, TIMEOUT, NULL, NULL, NULL);
    g_clear_object(&g.device);
    g.state = NONE;
    if (g.once) {
        g_main_loop_quit(g.loop);
        return;
    }
    if (g.waiting) take_client();
}

// No connection left: the client goes (and, started by systemd, so does
// the program).
static void maybe_release(void) {
    if (g.conns) return;
    if (g.state == NONE && g.once) {
        g_main_loop_quit(g.loop);
        return;
    }
    if (g.state != READY) return;
    if (g.once && g.service) g_socket_service_stop(g.service);
    g.state = RELEASING;
    g_signal_handler_disconnect(g.device, g.removed_id);
    QmiClient *client = QMI_CLIENT(g_steal_pointer(&g.uim));
    qmi_device_release_client(g.device, client, QMI_DEVICE_RELEASE_CLIENT_FLAGS_RELEASE_CID, TIMEOUT, NULL,
                              (GAsyncReadyCallback)released, NULL);
    g_object_unref(client);
}

static void line_ready(GDataInputStream *in, GAsyncResult *res, Conn *c) {
    gsize n = 0;
    gchar *line = g_data_input_stream_read_line_finish(in, res, &n, NULL);
    if (!line || n > MAX_LINE || c->ended) {
        g_free(line);
        c->ended = TRUE;
        process(c);
        return;
    }
    g_strchomp(line);
    g_queue_push_tail(&c->lines, line);
    g_data_input_stream_read_line_async(in, G_PRIORITY_DEFAULT, NULL, (GAsyncReadyCallback)line_ready, c);
    process(c);
}

static gboolean incoming(GSocketService *s, GSocketConnection *sc, GObject *source, gpointer unused) {
    (void)s, (void)source, (void)unused;
    Conn *c = g_new0(Conn, 1);
    c->sc = g_object_ref(sc);
    c->in = g_data_input_stream_new(g_io_stream_get_input_stream(G_IO_STREAM(sc)));
    c->channels = g_array_new(FALSE, FALSE, sizeof(Channel));
    g_queue_init(&c->lines);
    g.conns = g_list_append(g.conns, c);
    g_data_input_stream_read_line_async(c->in, G_PRIORITY_DEFAULT, NULL, (GAsyncReadyCallback)line_ready, c);
    return TRUE;
}

// systemd's socket (sd_listen_fds(3): LISTEN_PID ours, LISTEN_FDS 1, fd 3).
static int activated_fd(void) {
    const char *pid = getenv("LISTEN_PID"), *fds = getenv("LISTEN_FDS");
    if (!pid || !fds || atol(pid) != getpid() || atoi(fds) != 1) return -1;
    unsetenv("LISTEN_PID");
    unsetenv("LISTEN_FDS");
    unsetenv("LISTEN_FDNAMES");
    return 3;
}

static int listen_on(const char *path) {
    struct sockaddr_un a = {.sun_family = AF_UNIX};
    if (strlen(path) >= sizeof(a.sun_path)) return errno = ENAMETOOLONG, -1;
    strcpy(a.sun_path, path);
    unlink(path);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0 || bind(fd, (struct sockaddr *)&a, sizeof(a)) < 0 || chmod(path, 0600) < 0 || listen(fd, 8) < 0) return -1;
    return fd;
}

// --probe's end of the connection: each request written, its answer read
// and both printed, one after the other.
static struct {
    GSocketConnection *sc;
    GDataInputStream *in;
    const char *aid;
    gchar **apdus;  // those still to send
    guint8 channel;
    gboolean closed;
    // --probe-dir: dir alone.
    gboolean dir;
    int status;
} probe = {.status = 1};

// cla carrying logical channel n (ISO 7816-4 §5.4.1), as telephonyd's
// with_channel writes it.
static guint8 with_channel(guint8 cla, guint8 n) {
    return n < 4 ? (guint8)((cla & 0x9C) | n) : (guint8)((cla & 0x90) | 0x40 | (n - 4));
}

static void probe_ask(void);

static void probe_answer(GDataInputStream *in, GAsyncResult *res, gpointer unused) {
    (void)unused;
    g_autofree gchar *line = g_data_input_stream_read_line_finish(in, res, NULL, NULL);
    printf("%s\n", line ? line : "(the connection ended)");
    fflush(stdout);
    if (probe.dir) {
        if (line && (!strcmp(line, "ok") || g_str_has_prefix(line, "ok "))) probe.status = 0;
        g_io_stream_close(G_IO_STREAM(probe.sc), NULL, NULL);
        return;
    }
    if (line && !probe.channel) {
        g_auto(GStrv) w = g_strsplit(line, " ", 3);
        if (g_strv_length(w) == 3 && !strcmp(w[0], "ok") && number(w[1], &probe.channel)) probe.status = 0;
    }
    if (!line || !probe.channel) {
        g_io_stream_close(G_IO_STREAM(probe.sc), NULL, NULL);
        return;
    }
    probe_ask();
}

static void probe_ask(void) {
    g_autofree gchar *req = NULL;
    if (probe.dir) {
        req = g_strdup("dir");
    } else if (!probe.channel) {
        req = g_strdup_printf("open %s", probe.aid);
    } else if (*probe.apdus) {
        g_autoptr(GArray) apdu = unhex(*probe.apdus, 4, 261);
        if (apdu) g_array_index(apdu, guint8, 0) = with_channel(g_array_index(apdu, guint8, 0), probe.channel);
        g_autofree gchar *h = apdu ? hex((const guint8 *)apdu->data, apdu->len) : g_strdup(*probe.apdus);
        req = g_strdup_printf("transmit %u %s", probe.channel, h);
        probe.apdus++;
    } else if (!probe.closed) {
        req = g_strdup_printf("close %u", probe.channel);
        probe.closed = TRUE;
    } else {
        g_io_stream_close(G_IO_STREAM(probe.sc), NULL, NULL);
        return;
    }
    printf("%s\n", req);
    g_autofree gchar *line = g_strconcat(req, "\n", NULL);
    g_output_stream_write_all(g_io_stream_get_output_stream(G_IO_STREAM(probe.sc)), line, strlen(line), NULL, NULL, NULL);
    g_data_input_stream_read_line_async(probe.in, G_PRIORITY_DEFAULT, NULL, (GAsyncReadyCallback)probe_answer, NULL);
}

static int run_probe(gchar **args) {
    int sv[2];
    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, sv) < 0) {
        g_printerr("phone-qcom-uicc: %s\n", g_strerror(errno));
        return 1;
    }
    GSocket *ours = g_socket_new_from_fd(sv[0], NULL), *theirs = g_socket_new_from_fd(sv[1], NULL);
    GSocketConnection *sc = g_socket_connection_factory_create_connection(theirs);
    incoming(NULL, sc, NULL, NULL);
    g_object_unref(sc);
    g_object_unref(theirs);
    probe.sc = g_socket_connection_factory_create_connection(ours);
    g_object_unref(ours);
    probe.in = g_data_input_stream_new(g_io_stream_get_input_stream(G_IO_STREAM(probe.sc)));
    probe.aid = args[0];
    probe.apdus = args + 1;
    probe_ask();
    g_main_loop_run(g.loop);
    return probe.status;
}

int main(int argc, char **argv) {
    const char *dev = "qrtr://0", *path = NULL;
    gboolean probing = FALSE;
    g_autoptr(GPtrArray) args = g_ptr_array_new();
    g.proxy = g_strdup("qmi-proxy");
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--socket") && i + 1 < argc) path = argv[++i];
        else if (!strcmp(argv[i], "--proxy") && i + 1 < argc) g_free(g.proxy), g.proxy = g_strdup(argv[++i]);
        else if (!strcmp(argv[i], "--slot") && i + 1 < argc) g.slot = (guint8)atoi(argv[++i]);
        else if (!strcmp(argv[i], "--probe")) probing = TRUE;
        else if (!strcmp(argv[i], "--probe-dir")) probing = probe.dir = TRUE;
        else if (strstr(argv[i], "://")) dev = argv[i];
        else g_ptr_array_add(args, argv[i]);
    }
    g_ptr_array_add(args, NULL);
    signal(SIGPIPE, SIG_IGN);
    g.file = g_file_new_for_uri(dev);
    g.loop = g_main_loop_new(NULL, FALSE);
    if (probing) {
        gboolean aid = g_ptr_array_index(args, 0) != NULL;
        if (probe.dir ? aid : !aid) {
            g_printerr("phone-qcom-uicc: --probe <aid> [<apdu> ...], or --probe-dir alone\n");
            return 1;
        }
        g.once = TRUE;
        return run_probe((gchar **)args->pdata);
    }
    int fd = path ? listen_on(path) : activated_fd();
    g.once = !path;
    if (fd < 0) {
        g_printerr("phone-qcom-uicc: %s\n", path ? g_strerror(errno) : "no socket: --socket, or started by phone-qcom-uicc.socket");
        return 1;
    }
    g_autoptr(GError) e = NULL;
    GSocket *sock = g_socket_new_from_fd(fd, &e);
    g.service = g_socket_service_new();
    if (!sock || !g_socket_listener_add_socket(G_SOCKET_LISTENER(g.service), sock, NULL, &e)) {
        g_printerr("phone-qcom-uicc: %s\n", e->message);
        return 1;
    }
    g_object_unref(sock);
    g_signal_connect(g.service, "incoming", G_CALLBACK(incoming), NULL);
    g_socket_service_start(g.service);
    g_main_loop_run(g.loop);
    return 0;
}

// phone-qcom-uicc: the SIM's logical channels for phone-telephonyd, through
// the modem's UIM service: kario's "board's SIM channel program" (kario's
// 30-nfc.md §6.2, telephonyd/src/uicc_link.hpp), which phone-nfcd's reader
// SIM1 uses. ModemManager has no interface for them and the 6T's modem no
// AT port. QMI's Open Logical Channel (0x0042), Send APDU (0x003B) and
// Logical Channel (0x003F, to close one), Get File Attributes (0x0024),
// Read Record (0x0021) and Read Transparent (0x0020) go through qmi-proxy,
// as ModemManager's own requests do, so the modem keeps one owner.
//
//	phone-qcom-uicc [--socket PATH] [--proxy NAME] [--slot N] [qrtr://<node>]
//
// It serves the socket systemd hands it (phone-qcom-uicc.socket) or the one
// --socket names. A request a line, answered in the order they came, a line
// each, bytes in hex:
//
//	open <aid>                 ok <channel> <select>
//	openmf                     ok <channel> <select>
//	transmit <channel> <apdu>  ok <answer>
//	close <channel>            ok
//	dir                        ok [<record> ...]
//	ecc                        ok [<number>/<category> ...]
//	any of them                err noapplet|full|closed|nocard|nofile|failed [<text>]
//	any other line             err failed unknown request
//
// select is the applet's answer to the SELECT and answer the card's, each
// ending in the card's status word. openmf (kario's 30-nfc.md §6.2.1) is
// Open Logical Channel with the slot alone, no AID: MANAGE CHANNEL
// without a SELECT, the MF the channel's current file; select is what the
// modem gives with it, the card's status word at least (9000 when it
// gives none). A card or modem that opens no such channel answers
// noapplet: the card's status word of a command it does not take (68xx to
// 6Exx, but full's), or the modem's MissingArgument, InvalidArgument,
// NotSupported or SimFileNotFound, its words on stderr. Whether the
// Qualcomm modem opens a channel without an AID, and what it answers, is
// not verified (kario's 46-qcm6490-checklist.md). dir is EF_DIR ('2F00'
// under the MF), its first MAX_RECORDS records in their order, read in
// the card's own session on the slot (no channel, nothing written),
// answered within FILE_SECONDS; nofile: the card has no EF_DIR.
//
// ecc is the card's emergency numbers, EF_ECC ('6FB7'), which
// ModemManager reads with AT+CRSM alone: on a modem without an AT port
// its Sim.EmergencyNumbers stays empty. It is read in the primary
// provisioning session (no channel, nothing written), answered within
// FILE_SECONDS. On a USIM it is under ADF USIM ('7FFF'), linear fixed,
// each record a code of 3 bytes, an alpha identifier and the Emergency
// Service Category (TS 31.102 §4.2.21), its first MAX_RECORDS records
// read; on a 2G SIM under DF_GSM ('7F20'), transparent, up to GSM_CODES
// codes of 3 bytes (TS 51.011 §10.3.27), which have no category: 00.
// number is the code's BCD digits, the low nibble first, F ending it; a
// code with a digit A to E is no number, as TS 31.102 has only digits
// and F, and is left out, its bytes on stderr; a code with no digit (an
// empty record, all FF) is left out too. category is the card's byte in
// hex, as it has it. The numbers in record order; nofile: the card has
// no EF_ECC; failed: no provisioning session (uim-select not run), or one
// that is neither USIM nor SIM. Whether the modem lets the provisioning
// session read '6FB7' is not verified (kario's 46-qcm6490-checklist.md).
//
// A line longer than MAX_LINE ends the connection; any other line it does
// not know is refused and the connection stays. Channels and dir use the
// slot of the SIM's primary provisioning session (the card ModemManager
// uses, which uim-select opens), else --slot (1); ecc reads in that
// session, nocard when that slot has no card. One client of the UIM
// service is taken at the first request and kept while any connection is
// open, as channels may belong to the client that opened them; a
// connection's channels are closed on the card as it ends. With no
// connection left the client is released, and a program systemd started
// exits (systemd starts it again for the next connection). qmi-proxy going
// ends every connection: their channels went with it. --proxy names the
// proxy's abstract socket (qmi-proxy), tests/uicc-test.py's fake's.
//
//	phone-qcom-uicc --probe <aid> [<apdu> ...] [--proxy NAME] [--slot N] [qrtr://<node>]
//	phone-qcom-uicc --probe-mf [<apdu> ...] [--proxy NAME] [--slot N] [qrtr://<node>]
//	phone-qcom-uicc --probe-dir [--proxy NAME] [--slot N] [qrtr://<node>]
//	phone-qcom-uicc --probe-ecc [--proxy NAME] [--slot N] [qrtr://<node>]
//
// The tester's (kario's 45-6t-checklist.md §14.81): one connection as
// telephonyd's, through the same code. It opens a channel to aid, sends
// each APDU on it (its class byte given the channel, as telephonyd does),
// closes it, prints each request and answer, and exits 0 when the channel
// opened. --probe-mf does the same on the channel openmf opens.
// --probe-dir and --probe-ecc ask dir or ecc alone, print the request and
// the answer, and exit 0 when the file read.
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
// dir's and ecc's records at most, and a record's bytes (uicc_link.hpp
// kMaxRecords, kMaxRecord); their seconds from the line to the answer,
// telephonyd waiting 10 (kAnswer).
#define MAX_RECORDS 16
#define MAX_RECORD 255
#define FILE_SECONDS 9
// An emergency number's code in EF_ECC: its bytes; a 2G SIM's codes at
// most.
#define ECC_CODE 3
#define GSM_CODES 5

// The files dir and ecc read: the ID, QMI's path to it (from the MF, each
// ID low byte first), the name the answers give it, and a record's bytes
// at least.
typedef struct {
    guint16 id;
    guint8 path[4], path_len;
    const char *name;
    guint16 least;
} File;
// EF_DIR under the MF, in the card's own session on the slot.
static const File ef_dir = {0x2F00, {0x00, 0x3F}, 2, "EF_DIR", 1};
// EF_ECC in the provisioning session: under ADF USIM on a USIM, a record
// a code and its category at least; under DF_GSM on a 2G SIM.
static const File ef_ecc = {0x6FB7, {0x00, 0x3F, 0xFF, 0x7F}, 4, "EF_ECC", ECC_CODE + 1};
static const File ef_ecc_gsm = {0x6FB7, {0x00, 0x3F, 0x20, 0x7F}, 4, "EF_ECC", ECC_CODE + 1};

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
    // dir and ecc: the file read, its record size and count, the next
    // record to read, and the answer so far ("ok" and the records read).
    const File *file;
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

// openmf's channel refused: the card's status word of a command it does
// not take, or the modem not carrying a request without an AID.
static gboolean mf_refused(GError *e, gboolean sw, guint16 w) {
    return (sw && w >= 0x6800 && w < 0x6F00) || g_error_matches(e, QMI_PROTOCOL_ERROR, QMI_PROTOCOL_ERROR_MISSING_ARGUMENT) ||
           g_error_matches(e, QMI_PROTOCOL_ERROR, QMI_PROTOCOL_ERROR_INVALID_ARGUMENT) ||
           g_error_matches(e, QMI_PROTOCOL_ERROR, QMI_PROTOCOL_ERROR_NOT_SUPPORTED);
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
        gboolean full = (sw && (w == 0x6A81 || w == 0x6881 || w == 0x6A84)) ||
                        g_error_matches(e, QMI_PROTOCOL_ERROR, QMI_PROTOCOL_ERROR_INSUFFICIENT_RESOURCES);
        if ((sw && w == 0x6A82) || g_error_matches(e, QMI_PROTOCOL_ERROR, QMI_PROTOCOL_ERROR_SIM_FILE_NOT_FOUND) ||
            (!a->aid && !full && mf_refused(e, sw, w))) {
            if (!a->aid && sw) g_printerr("phone-qcom-uicc: no channel without an AID: %s (the card: %04X)\n", e->message, w);
            else if (!a->aid) g_printerr("phone-qcom-uicc: no channel without an AID: %s\n", e->message);
            say(c, "err noapplet");
        } else if (full) say(c, "err full");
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
        // openmf: no AID, so no SELECT and no P2 for one.
        if (a->aid) {
            qmi_message_uim_open_logical_channel_input_set_aid(in, a->aid, NULL);
            qmi_message_uim_open_logical_channel_input_set_file_control_information(in, QMI_UIM_FILE_CONTROL_INFORMATION_FCI, NULL);
        }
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

// Whole seconds left of dir's or ecc's FILE_SECONDS, a QMI timeout never
// running past them; 0 when none are.
static guint file_left(Conn *c) {
    gint64 us = c->taken + FILE_SECONDS * G_USEC_PER_SEC - g_get_monotonic_time();
    return us > 0 ? (guint)(us / G_USEC_PER_SEC) : 0;
}

static void file_next(Ask *a);

static void status_after_file(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(QmiMessageUimGetCardStatusOutput) out = qmi_client_uim_get_card_status_finish(uim, res, NULL);
    guint8 slot = 0;
    GArray *cards = cards_of(out, &slot);
    if (cards && !card_in(cards, a->slot)) card_gone(c, a->slot);
    else say(c, "err failed %s", a->why);
    ask_free(a);
    done(c);
}

// A step of dir or ecc the modem refused: no such file (QMI's
// SimFileNotFound, or the card's 6A82, a 2G SIM's 9404), else the modem's
// words, or nocard when the card went.
static void file_refused(Ask *a, GError *e, gboolean sw, guint16 w) {
    Conn *c = a->c;
    guint left = file_left(c);
    if ((sw && (w == 0x6A82 || w == 0x9404)) || g_error_matches(e, QMI_PROTOCOL_ERROR, QMI_PROTOCOL_ERROR_SIM_FILE_NOT_FOUND)) {
        say(c, "err nofile");
    } else {
        a->why = sw ? g_strdup_printf("%s (the card: %04X)", e->message, w) : g_strdup(e->message);
        if (g.uim && left) {
            qmi_client_uim_get_card_status(g.uim, NULL, left, NULL, (GAsyncReadyCallback)status_after_file, a);
            return;
        }
        say(c, "err failed %s", a->why);
    }
    ask_free(a);
    done(c);
}

// The type of the primary provisioning session's application in *type;
// FALSE when there is no such session.
static gboolean session_app(QmiMessageUimGetCardStatusOutput *out, GArray *cards, QmiUimCardApplicationType *type) {
    guint16 gw = 0xFFFF;
    qmi_message_uim_get_card_status_output_get_card_status(out, &gw, NULL, NULL, NULL, NULL, NULL);
    guint card = gw >> 8, app = gw & 0xFF;
    if (gw == 0xFFFF || card >= cards->len) return FALSE;
    GArray *apps = g_array_index(cards, QmiMessageUimGetCardStatusOutputCardStatusCardsElement, card).applications;
    if (!apps || app >= apps->len) return FALSE;
    *type = g_array_index(apps, QmiMessageUimGetCardStatusOutputCardStatusCardsElementApplicationsElementV2, app).type;
    return TRUE;
}

// dir's card session on the slot, else ecc's provisioning session.
static QmiUimSessionType session_of(Ask *a) {
    return a->file == &ef_dir ? card_sessions[a->slot - 1] : QMI_UIM_SESSION_TYPE_PRIMARY_GW_PROVISIONING;
}

static void status_for_file(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimGetCardStatusOutput) out = qmi_client_uim_get_card_status_finish(uim, res, &e);
    GArray *cards = cards_of(out, &a->slot);
    QmiUimCardApplicationType app = QMI_UIM_CARD_APPLICATION_TYPE_UNKNOWN;
    if (!cards || !g.uim) {
        say(c, "err failed the card's status: %s", e ? e->message : g.uim ? "it does not read" : "no client");
    } else if (!card_in(cards, a->slot)) {
        card_gone(c, a->slot);
    } else if (a->file == &ef_dir && (gsize)a->slot > G_N_ELEMENTS(card_sessions)) {
        say(c, "err failed no card session on slot %u", a->slot);
    } else if (a->file != &ef_dir && !session_app(out, cards, &app)) {
        say(c, "err failed no provisioning session");
    } else if (a->file != &ef_dir && app != QMI_UIM_CARD_APPLICATION_TYPE_USIM && app != QMI_UIM_CARD_APPLICATION_TYPE_SIM) {
        const char *t = qmi_uim_card_application_type_get_string(app);
        say(c, "err failed no USIM or SIM in the provisioning session: %s", t ? t : "an unknown application");
    } else {
        if (app == QMI_UIM_CARD_APPLICATION_TYPE_SIM) a->file = &ef_ecc_gsm;
        file_next(a);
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
        file_refused(a, e, sw, (guint16)(sw1 << 8 | sw2));
        return;
    }
    if (!qmi_message_uim_get_file_attributes_output_get_file_attributes(out, NULL, NULL, &type, &size, &count, NULL, NULL, NULL, NULL, NULL,
                                                                        NULL, NULL, NULL, NULL, NULL, NULL, &e)) {
        say(c, "err failed %s's attributes: %s", a->file->name, e->message);
    } else if (type != QMI_UIM_FILE_TYPE_LINEAR_FIXED) {
        const char *t = qmi_uim_file_type_get_string(type);
        say(c, "err failed %s is not a linear fixed file: %s", a->file->name, t ? t : "of an unknown type");
    } else if (count && (size < a->file->least || size > MAX_RECORD)) {
        say(c, "err failed %s's records are %u bytes", a->file->name, size);
    } else {
        a->size = size;
        a->count = MIN(count, MAX_RECORDS);
        a->next = 1;
        a->records = g_string_new("ok");
        file_next(a);
        return;
    }
    ask_free(a);
    done(c);
}

// EF_ECC's code n with its category onto the answer: its BCD digits, the
// low nibble first, up to an F. Nothing for a code with no digit; nothing
// for one with a digit A to E either, said on stderr.
static void ecc_append(GString *answer, guint n, const guint8 *code, guint8 category) {
    char digits[2 * ECC_CODE + 1];
    guint k = 0;
    for (; k < 2 * ECC_CODE; k++) {
        guint8 d = k % 2 ? code[k / 2] >> 4 : code[k / 2] & 0x0F;
        if (d == 0xF) break;
        if (d > 9) {
            g_autofree gchar *h = hex(code, ECC_CODE);
            g_printerr("phone-qcom-uicc: EF_ECC's code %u is not BCD, left out: %s\n", n, h);
            return;
        }
        digits[k] = (char)('0' + d);
    }
    digits[k] = 0;
    if (k) g_string_append_printf(answer, " %s/%02x", digits, category);
}

static void record_ready(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimReadRecordOutput) out = qmi_client_uim_read_record_finish(uim, res, &e);
    guint8 sw1 = 0x90, sw2 = 0x00;
    gboolean sw = out && qmi_message_uim_read_record_output_get_card_result(out, &sw1, &sw2, NULL);
    GArray *record = NULL;
    if (!out || !qmi_message_uim_read_record_output_get_result(out, &e)) {
        file_refused(a, e, sw, (guint16)(sw1 << 8 | sw2));
        return;
    }
    if (!qmi_message_uim_read_record_output_get_read_result(out, &record, &e)) {
        say(c, "err failed %s's record %u: %s", a->file->name, a->next, e->message);
    } else if (record->len < a->file->least || record->len > MAX_RECORD) {
        say(c, "err failed %s's record %u is %u bytes", a->file->name, a->next, record->len);
    } else {
        const guint8 *r = (const guint8 *)record->data;
        if (a->file == &ef_dir) {
            g_autofree gchar *h = hex(r, record->len);
            g_string_append_printf(a->records, " %s", h);
        } else {
            ecc_append(a->records, a->next, r, r[record->len - 1]);
        }
        a->next++;
        file_next(a);
        return;
    }
    ask_free(a);
    done(c);
}

// A 2G SIM's EF_ECC, read whole: its first GSM_CODES codes.
static void transparent_ready(QmiClientUim *uim, GAsyncResult *res, Ask *a) {
    Conn *c = a->c;
    g_autoptr(GError) e = NULL;
    g_autoptr(QmiMessageUimReadTransparentOutput) out = qmi_client_uim_read_transparent_finish(uim, res, &e);
    guint8 sw1 = 0x90, sw2 = 0x00;
    gboolean sw = out && qmi_message_uim_read_transparent_output_get_card_result(out, &sw1, &sw2, NULL);
    GArray *content = NULL;
    if (!out || !qmi_message_uim_read_transparent_output_get_result(out, &e)) {
        file_refused(a, e, sw, (guint16)(sw1 << 8 | sw2));
        return;
    }
    if (!qmi_message_uim_read_transparent_output_get_read_result(out, &content, &e)) {
        say(c, "err failed EF_ECC: %s", e->message);
    } else {
        a->records = g_string_new("ok");
        for (guint n = 1; n <= GSM_CODES && n * ECC_CODE <= content->len; n++)
            ecc_append(a->records, n, (const guint8 *)content->data + (n - 1) * ECC_CODE, 0);
        say(c, "%s", a->records->str);
    }
    ask_free(a);
    done(c);
}

// dir's or ecc's next question to the modem (the card's status, the
// file's attributes, each record; a 2G SIM's EF_ECC whole), or its answer.
static void file_next(Ask *a) {
    Conn *c = a->c;
    guint left = file_left(c);
    g_autoptr(GArray) none = g_array_new(FALSE, FALSE, 1);
    g_autoptr(GArray) path = g_array_new(FALSE, FALSE, 1);
    g_array_append_vals(path, a->file->path, a->file->path_len);
    if (a->records && a->next > a->count) {
        say(c, "%s", a->records->str);
    } else if (!g.uim) {
        say(c, "err failed no client");
    } else if (!left) {
        say(c, "err failed %s took longer than %d s", a->file->name, FILE_SECONDS);
    } else if (!a->slot) {
        qmi_client_uim_get_card_status(g.uim, NULL, left, NULL, (GAsyncReadyCallback)status_for_file, a);
        return;
    } else if (a->file == &ef_ecc_gsm) {
        g_autoptr(QmiMessageUimReadTransparentInput) in = qmi_message_uim_read_transparent_input_new();
        qmi_message_uim_read_transparent_input_set_session(in, session_of(a), none, NULL);
        qmi_message_uim_read_transparent_input_set_file(in, a->file->id, path, NULL);
        qmi_message_uim_read_transparent_input_set_read_information(in, 0, 0, NULL);
        qmi_client_uim_read_transparent(g.uim, in, left, NULL, (GAsyncReadyCallback)transparent_ready, a);
        return;
    } else if (!a->records) {
        g_autoptr(QmiMessageUimGetFileAttributesInput) in = qmi_message_uim_get_file_attributes_input_new();
        qmi_message_uim_get_file_attributes_input_set_session(in, session_of(a), none, NULL);
        qmi_message_uim_get_file_attributes_input_set_file(in, a->file->id, path, NULL);
        qmi_client_uim_get_file_attributes(g.uim, in, left, NULL, (GAsyncReadyCallback)attributes_ready, a);
        return;
    } else {
        g_autoptr(QmiMessageUimReadRecordInput) in = qmi_message_uim_read_record_input_new();
        qmi_message_uim_read_record_input_set_session(in, session_of(a), none, NULL);
        qmi_message_uim_read_record_input_set_file(in, a->file->id, path, NULL);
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
    } else if (n == 1 && !strcmp(w[0], "openmf")) {
        qmi_client_uim_get_card_status(g.uim, NULL, TIMEOUT, NULL, (GAsyncReadyCallback)status_for_open, ask(c));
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
        Ask *a = ask(c);
        a->file = &ef_dir;
        file_next(a);
    } else if (n == 1 && !strcmp(w[0], "ecc")) {
        Ask *a = ask(c);
        a->file = &ef_ecc;
        file_next(a);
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
    // --probe-mf: openmf for open.
    gboolean mf;
    // --probe-dir, --probe-ecc: dir or ecc alone.
    gboolean dir, ecc;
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
    if (probe.dir || probe.ecc) {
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
    if (probe.dir || probe.ecc) {
        req = g_strdup(probe.dir ? "dir" : "ecc");
    } else if (!probe.channel) {
        req = probe.mf ? g_strdup("openmf") : g_strdup_printf("open %s", probe.aid);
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
    probe.aid = probe.mf ? NULL : args[0];
    probe.apdus = probe.mf ? args : args + 1;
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
        else if (!strcmp(argv[i], "--probe-mf")) probing = probe.mf = TRUE;
        else if (!strcmp(argv[i], "--probe-dir")) probing = probe.dir = TRUE;
        else if (!strcmp(argv[i], "--probe-ecc")) probing = probe.ecc = TRUE;
        else if (strstr(argv[i], "://")) dev = argv[i];
        else g_ptr_array_add(args, argv[i]);
    }
    g_ptr_array_add(args, NULL);
    signal(SIGPIPE, SIG_IGN);
    g.file = g_file_new_for_uri(dev);
    g.loop = g_main_loop_new(NULL, FALSE);
    if (probing) {
        gboolean aid = g_ptr_array_index(args, 0) != NULL;
        if ((probe.dir || probe.ecc) ? aid || probe.mf || (probe.dir && probe.ecc) : !aid && !probe.mf) {
            g_printerr("phone-qcom-uicc: --probe <aid> [<apdu> ...], --probe-mf [<apdu> ...], --probe-dir alone, or --probe-ecc alone\n");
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

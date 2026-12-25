/* 81voltd's connections (its qvd-modem.c and qvd-connection.c, patched or
 * not) against a fake ModemManager on the bus dbus-run-session gives it,
 * the harness doing what qvd-server.c does for the modem's IMS: Start
 * Connection (qvd_modem_get_connection, then qvd_connection_connect), Stop
 * Connection (qvd_connection_disconnect) and the Connection Changed
 * indications (qvd-connection-address-changed). The fake runs in a thread
 * of its own, as ModemManager is a process of its own: 81voltd's sync
 * calls wait for its answers.
 *     dbus-run-session -- harness <scenario>
 * prints what happens, a line each with the seconds since it started:
 * "mm: " the fake's, "ims: " the modem's side, "log: " and "err: " what
 * 81voltd logs, "step: " the scenario's; "FAIL: " and exit 1 when
 * something it waits for does not come or something it must not see does.
 */
#include <gio/gio.h>
#include <libmm-glib.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "qvd-connection.h"
#include "qvd-modem.h"

#define MM_NAME "org.freedesktop.ModemManager1"
#define MM_PATH "/org/freedesktop/ModemManager1"
#define MODEM_PATH MM_PATH "/Modem/0"
/* What ModemManager answered in report 019 (modem-failure-0250.txt). */
#define IPV6_ONLY "org.freedesktop.ModemManager1.Error.MobileEquipment.Ipv6OnlyAllowed"
#define IPV6_ONLY_MSG "IPv6 only allowed: pdn-ipv4-call-disallowed: IPv6 only allowed"
#define DATA_ADDR "2001:db8:d::1"

enum { QRTR = 1, DATA = 2 };

static GMutex lock;
static GPtrArray *notes;
static gint64 t0;

static void note(const char *fmt, ...)
{
	va_list ap;
	char *s;

	va_start(ap, fmt);
	s = g_strdup_vprintf(fmt, ap);
	va_end(ap);
	g_strchomp(s);
	g_mutex_lock(&lock);
	printf("%7.2f %s\n", (g_get_monotonic_time() - t0) / 1e6, s);
	fflush(stdout);
	g_ptr_array_add(notes, s);
	g_mutex_unlock(&lock);
}

static G_GNUC_NORETURN void fail(const char *fmt, ...)
{
	va_list ap;

	va_start(ap, fmt);
	printf("FAIL: ");
	vprintf(fmt, ap);
	printf("\n");
	va_end(ap);
	exit(1);
}

static guint count(const char *what)
{
	guint i, n = 0;

	g_mutex_lock(&lock);
	for (i = 0; i < notes->len; i++)
		if (strstr(notes->pdata[i], what) != NULL)
			n++;
	g_mutex_unlock(&lock);
	return n;
}

static void spin(guint ms)
{
	gint64 end = g_get_monotonic_time() + (gint64)ms * 1000;

	while (g_get_monotonic_time() < end)
		g_main_context_iteration(NULL, TRUE);
}

/* Until the n-th line with what, at most ms. */
static void await(const char *what, guint n, guint ms)
{
	gint64 end = g_get_monotonic_time() + (gint64)ms * 1000;

	while (count(what) < n) {
		if (g_get_monotonic_time() > end)
			fail("no \"%s\" (%u) within %u ms", what, n, ms);
		g_main_context_iteration(NULL, TRUE);
	}
}

static void refute(const char *what)
{
	if (count(what) != 0)
		fail("\"%s\"", what);
}

static gboolean tick(gpointer data)
{
	return G_SOURCE_CONTINUE;
}

static void on_log(const gchar *domain, GLogLevelFlags level, const gchar *msg, gpointer data)
{
	const char *name = level & G_LOG_LEVEL_ERROR ? "ERROR"
		: level & G_LOG_LEVEL_CRITICAL ? "CRITICAL"
		: level & G_LOG_LEVEL_WARNING ? "WARNING"
		: NULL;

	if (domain == NULL || name != NULL)
		note("log: %s%s%s%s%s", name ? name : "", name ? ": " : "",
		     domain ? domain : "", domain ? ": " : "", msg);
}

static void on_printerr(const gchar *s)
{
	note("err: %s", s);
}

/* The fake ModemManager, touched only in its thread. */
static struct {
	GMainContext *ctx;
	GDBusConnection *bus;
	GDBusObjectManagerServer *om;
	MmGdbusOrgFreedesktopModemManager1 *manager;
	MmGdbusModem *modem;
	GPtrArray *bearers; /* MmGdbusBearer, the n-th at Bearer/n; NULL once deleted */
	gint refuse_connect;
	gint refuse_create;
} mm;

static GVariant *ip_config(const char *addr)
{
	GVariantBuilder b;

	g_variant_builder_init(&b, G_VARIANT_TYPE("a{sv}"));
	if (addr != NULL) {
		g_variant_builder_add(&b, "{sv}", "method", g_variant_new_uint32(MM_BEARER_IP_METHOD_STATIC));
		g_variant_builder_add(&b, "{sv}", "address", g_variant_new_string(addr));
		g_variant_builder_add(&b, "{sv}", "prefix", g_variant_new_uint32(64));
	}
	return g_variant_builder_end(&b);
}

static const char *apn_of(MmGdbusBearer *b)
{
	GVariant *props = mm_gdbus_bearer_get_properties(b);
	const char *apn = NULL;

	if (props != NULL)
		g_variant_lookup(props, "apn", "&s", &apn);
	return apn != NULL ? apn : "";
}

static void set_bearers(void)
{
	GPtrArray *paths = g_ptr_array_new_with_free_func(g_free);
	guint i;

	for (i = 0; i < mm.bearers->len; i++)
		if (mm.bearers->pdata[i] != NULL)
			g_ptr_array_add(paths, g_strdup_printf(MM_PATH "/Bearer/%u", i));
	g_ptr_array_add(paths, NULL);
	mm_gdbus_modem_set_bearers(mm.modem, (const gchar *const *)paths->pdata);
	g_ptr_array_unref(paths);
}

static gboolean fake_connect(MmGdbusBearer *b, GDBusMethodInvocation *inv, gpointer data)
{
	guint i = GPOINTER_TO_UINT(data);
	char *addr;

	if (g_atomic_int_get(&mm.refuse_connect) > 0) {
		g_atomic_int_add(&mm.refuse_connect, -1);
		note("mm: Connect Bearer/%u (apn %s): refused", i, apn_of(b));
		g_dbus_method_invocation_return_dbus_error(inv, IPV6_ONLY, IPV6_ONLY_MSG);
		return TRUE;
	}
	addr = g_strdup_printf("2001:db8::%x", i + 1);
	mm_gdbus_bearer_set_ip6_config(b, ip_config(addr));
	mm_gdbus_bearer_set_connected(b, TRUE);
	note("mm: Connect Bearer/%u (apn %s): %s", i, apn_of(b), addr);
	g_free(addr);
	mm_gdbus_bearer_complete_connect(b, inv);
	return TRUE;
}

static gboolean fake_disconnect(MmGdbusBearer *b, GDBusMethodInvocation *inv, gpointer data)
{
	note("mm: Disconnect Bearer/%u (apn %s)", GPOINTER_TO_UINT(data), apn_of(b));
	mm_gdbus_bearer_set_connected(b, FALSE);
	mm_gdbus_bearer_set_ip6_config(b, ip_config(NULL));
	mm_gdbus_bearer_complete_disconnect(b, inv);
	return TRUE;
}

static char *add_bearer(GVariant *props, const char *addr)
{
	MmGdbusBearer *b = mm_gdbus_bearer_skeleton_new();
	guint i = mm.bearers->len;
	char *path = g_strdup_printf(MM_PATH "/Bearer/%u", i);
	GError *err = NULL;

	mm_gdbus_bearer_set_properties(b, props);
	mm_gdbus_bearer_set_connected(b, addr != NULL);
	mm_gdbus_bearer_set_ip4_config(b, ip_config(NULL));
	mm_gdbus_bearer_set_ip6_config(b, ip_config(addr));
	g_signal_connect(b, "handle-connect", G_CALLBACK(fake_connect), GUINT_TO_POINTER(i));
	g_signal_connect(b, "handle-disconnect", G_CALLBACK(fake_disconnect), GUINT_TO_POINTER(i));
	if (!g_dbus_interface_skeleton_export(G_DBUS_INTERFACE_SKELETON(b), mm.bus, path, &err))
		fail("export %s: %s", path, err->message);
	g_ptr_array_add(mm.bearers, b);
	set_bearers();
	return path;
}

static gboolean fake_create_bearer(MmGdbusModem *modem, GDBusMethodInvocation *inv, GVariant *props, gpointer data)
{
	char *p = g_variant_print(props, FALSE);
	char *path;

	if (g_atomic_int_get(&mm.refuse_create) > 0) {
		g_atomic_int_add(&mm.refuse_create, -1);
		note("mm: CreateBearer %s: refused", p);
		g_dbus_method_invocation_return_dbus_error(inv, "org.freedesktop.ModemManager1.Error.Core.Failed",
							   "Cannot create bearer: no free bearer");
	} else {
		path = add_bearer(props, NULL);
		note("mm: CreateBearer %s: %s", p, path + strlen(MM_PATH "/"));
		mm_gdbus_modem_complete_create_bearer(modem, inv, path);
		g_free(path);
	}
	g_free(p);
	return TRUE;
}

static void fake_up(gpointer data)
{
	guint flags = GPOINTER_TO_UINT(data);
	MmGdbusObjectSkeleton *obj;
	GVariantBuilder ports, props;
	GError *err = NULL;
	GVariant *r;

	mm.bus = g_dbus_connection_new_for_address_sync(g_getenv("DBUS_SYSTEM_BUS_ADDRESS"),
							G_DBUS_CONNECTION_FLAGS_AUTHENTICATION_CLIENT |
							G_DBUS_CONNECTION_FLAGS_MESSAGE_BUS_CONNECTION,
							NULL, NULL, &err);
	if (mm.bus == NULL)
		fail("the fake's bus: %s", err->message);
	mm.bearers = g_ptr_array_new();
	mm.manager = mm_gdbus_org_freedesktop_modem_manager1_skeleton_new();
	mm_gdbus_org_freedesktop_modem_manager1_set_version(mm.manager, "1.24.0");
	if (!g_dbus_interface_skeleton_export(G_DBUS_INTERFACE_SKELETON(mm.manager), mm.bus, MM_PATH, &err))
		fail("export %s: %s", MM_PATH, err->message);
	mm.om = g_dbus_object_manager_server_new(MM_PATH);
	mm.modem = mm_gdbus_modem_skeleton_new();
	g_variant_builder_init(&ports, G_VARIANT_TYPE("a(su)"));
	g_variant_builder_add(&ports, "(su)", flags & QRTR ? "qrtr0" : "cdc-wdm0", MM_MODEM_PORT_TYPE_QMI);
	mm_gdbus_modem_set_ports(mm.modem, g_variant_builder_end(&ports));
	g_signal_connect(mm.modem, "handle-create-bearer", G_CALLBACK(fake_create_bearer), NULL);
	if (flags & DATA) {
		/* telephonyd's, connected before 81voltd asks for anything */
		g_variant_builder_init(&props, G_VARIANT_TYPE("a{sv}"));
		g_variant_builder_add(&props, "{sv}", "apn", g_variant_new_string("cmnet"));
		g_variant_builder_add(&props, "{sv}", "ip-type", g_variant_new_uint32(MM_BEARER_IP_FAMILY_IPV4V6));
		g_free(add_bearer(g_variant_builder_end(&props), DATA_ADDR));
	}
	obj = mm_gdbus_object_skeleton_new(MODEM_PATH);
	mm_gdbus_object_skeleton_set_modem(obj, mm.modem);
	g_dbus_object_manager_server_export(mm.om, G_DBUS_OBJECT_SKELETON(obj));
	g_object_unref(obj);
	g_dbus_object_manager_server_set_connection(mm.om, mm.bus);
	r = g_dbus_connection_call_sync(mm.bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
					"RequestName", g_variant_new("(su)", MM_NAME, 4 /* DO_NOT_QUEUE */),
					G_VARIANT_TYPE("(u)"), G_DBUS_CALL_FLAGS_NONE, -1, NULL, &err);
	if (r == NULL)
		fail("RequestName: %s", err->message);
	g_variant_unref(r);
	note("mm: up, %s modem%s", flags & QRTR ? "the QRTR" : "a USB", flags & DATA ? ", the data bearer at Bearer/0" : "");
}

#define ABRUPT NULL
#define TIDY GUINT_TO_POINTER(1)

/* As ModemManager exits: its name gone, the modem removed first if TIDY
 * (report 019's ModemManager was stopped by systemd). */
static void fake_down(gpointer tidy)
{
	guint i;

	if (tidy != NULL) {
		g_dbus_object_manager_server_unexport(mm.om, MODEM_PATH);
		g_dbus_connection_flush_sync(mm.bus, NULL, NULL);
	}
	g_dbus_connection_close_sync(mm.bus, NULL, NULL);
	for (i = 0; i < mm.bearers->len; i++) {
		if (mm.bearers->pdata[i] == NULL)
			continue;
		g_dbus_interface_skeleton_unexport(mm.bearers->pdata[i]);
		g_object_unref(mm.bearers->pdata[i]);
	}
	g_ptr_array_unref(mm.bearers);
	g_dbus_interface_skeleton_unexport(G_DBUS_INTERFACE_SKELETON(mm.manager));
	g_clear_object(&mm.manager);
	g_clear_object(&mm.om);
	g_clear_object(&mm.modem);
	g_clear_object(&mm.bus);
	note("mm: gone%s", tidy != NULL ? ", the modem removed first" : "");
}

/* As ModemManager's DeleteBearer for someone else (mmcli -m any --delete-bearer). */
static void fake_delete(gpointer data)
{
	guint i = GPOINTER_TO_UINT(data);

	g_dbus_interface_skeleton_unexport(mm.bearers->pdata[i]);
	g_clear_object(&mm.bearers->pdata[i]);
	set_bearers();
	note("mm: Bearer/%u deleted", i);
}

static gpointer fake_thread(gpointer data)
{
	g_main_context_push_thread_default(mm.ctx);
	g_main_loop_run(g_main_loop_new(mm.ctx, FALSE));
	return NULL;
}

struct call {
	void (*fn)(gpointer);
	gpointer arg;
	gboolean done;
};
static GCond called;

static gboolean run_call(gpointer data)
{
	struct call *c = data;

	c->fn(c->arg);
	g_mutex_lock(&lock);
	c->done = TRUE;
	g_cond_signal(&called);
	g_mutex_unlock(&lock);
	return G_SOURCE_REMOVE;
}

/* Not g_main_context_invoke: that runs fn in this thread while the fake's
 * thread has not taken its context yet. */
static void in_fake(void (*fn)(gpointer), gpointer arg)
{
	struct call c = { fn, arg, FALSE };
	GSource *src = g_idle_source_new();

	g_source_set_callback(src, run_call, &c, NULL);
	g_source_attach(src, mm.ctx);
	g_source_unref(src);
	g_mutex_lock(&lock);
	while (!c.done)
		g_cond_wait(&called, &lock);
	g_mutex_unlock(&lock);
}

/* The modem's IMS, as qvd-server.c serves it. */
static QVDModem *modem;

struct start {
	QVDConnection *conn;
	guint local;
};

static void on_address(QVDModem *m, QVDConnection *conn, gint ip_type, const gchar *addr, gpointer data)
{
	guint8 local;

	if (ip_type != MM_BEARER_IP_FAMILY_IPV4 && ip_type != MM_BEARER_IP_FAMILY_IPV6)
		fail("an indication for IP type %d", ip_type);
	qvd_connection_get_handles(conn, NULL, NULL, &local);
	note("ims: Connection Changed %u: %s", local, addr != NULL ? addr : "no address");
}

static void on_opened(GObject *obj, GAsyncResult *res, gpointer data)
{
	struct start *s = data;
	GError *err = NULL;

	if (!qvd_modem_get_connection_finish(QVD_MODEM(obj), res, &err)) {
		note("ims: Start Connection %u refused: %s", s->local, err->message);
		g_error_free(err);
		return;
	}
	qvd_connection_connect(s->conn);
	qvd_connection_set_handles(s->conn, 1, 100 + s->local, s->local);
	note("ims: Start Connection %u: opened", s->local);
}

static struct start *start(guint local)
{
	struct start *s = g_new0(struct start, 1);

	s->local = local;
	note("ims: Start Connection %u (apn ims, IPv6, profile 1)", local);
	s->conn = qvd_modem_get_connection(modem, "ims", MM_BEARER_IP_FAMILY_IPV6, 1, NULL, on_opened, s);
	return s;
}

static void stop(struct start *s)
{
	note("ims: Stop Connection %u", s->local);
	qvd_connection_disconnect(s->conn);
	g_clear_object(&s->conn);
}

static void new_modem(void)
{
	GError *err = NULL;

	modem = qvd_modem_new(&err);
	if (modem == NULL)
		fail("qvd_modem_new: %s", err->message);
	g_signal_connect(modem, "qvd-connection-address-changed", G_CALLBACK(on_address), NULL);
}

/* Report 019: the connection refused, stopped, then ModemManager exits. */
static void vanish(void)
{
	struct start *s;

	g_atomic_int_set(&mm.refuse_connect, 1);
	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	new_modem();
	s = start(1);
	await("mm: Connect Bearer/0 (apn ims): refused", 1, 5000);
	spin(1000);
	stop(s);
	await("mm: Disconnect Bearer/0", 1, 5000);
	spin(500);
	note("step: ModemManager exits");
	in_fake(fake_down, ABRUPT);
	spin(2000);
	note("step: ModemManager starts again");
	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	await("log: New ModemManager QRTR modem detected", 1, 5000);
	start(2);
	await("ims: Connection Changed 2: 2001:db8::1", 1, 5000);
}

/* ModemManager exits with the connection up; started again, its Bearer/0
 * is telephonyd's. */
static void vanish_active(void)
{
	struct start *s;

	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	new_modem();
	s = start(1);
	await("ims: Connection Changed 1: 2001:db8::1", 1, 5000);
	note("step: ModemManager exits");
	in_fake(fake_down, TIDY);
	await("ims: Connection Changed 1: no address", 1, 5000);
	spin(1000);
	note("step: ModemManager starts again");
	in_fake(fake_up, GUINT_TO_POINTER(QRTR | DATA));
	await("log: New ModemManager QRTR modem detected", 1, 5000);
	spin(1500);
	stop(s);
	spin(1500);
	start(2);
	await("ims: Connection Changed 2: 2001:db8::2", 1, 5000);
	refute("mm: Disconnect Bearer/0 (apn cmnet)");
	refute(": " DATA_ADDR);
}

/* The bearer deleted by someone else while connected, then ModemManager exits. */
static void bearer_deleted(void)
{
	struct start *s;

	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	new_modem();
	s = start(1);
	await("ims: Connection Changed 1: 2001:db8::1", 1, 5000);
	note("step: the bearer deleted");
	in_fake(fake_delete, GUINT_TO_POINTER(0));
	await("ims: Connection Changed 1: no address", 1, 5000);
	stop(s);
	spin(1000);
	note("step: ModemManager exits");
	in_fake(fake_down, ABRUPT);
	spin(2000);
	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	await("log: New ModemManager QRTR modem detected", 1, 5000);
	start(2);
	await("ims: Connection Changed 2: 2001:db8::1", 1, 5000);
	refute("mm: Disconnect");
}

/* Connect refused twice (report 019's answer), then connected; stopped and
 * started again, refused, then stopped while it waits to try again. */
static void refused(void)
{
	struct start *s;
	guint n;

	g_atomic_int_set(&mm.refuse_connect, 2);
	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	new_modem();
	s = start(1);
	await("mm: Connect Bearer/0 (apn ims): refused", 2, 10000);
	await("mm: Connect Bearer/0 (apn ims): 2001:db8::1", 1, 15000);
	await("ims: Connection Changed 1: 2001:db8::1", 1, 5000);
	note("step: stopped, started again and refused");
	g_atomic_int_set(&mm.refuse_connect, 100);
	stop(s);
	await("ims: Connection Changed 1: no address", 1, 5000);
	s = start(2);
	await("mm: Connect Bearer/0 (apn ims): refused", 3, 5000);
	spin(1000);
	stop(s);
	n = count("mm: Connect");
	spin(7000);
	if (count("mm: Connect") != n)
		fail("connected again after the Stop");
}

/* CreateBearer refused once: the next Start creates it again. */
static void create_refused(void)
{
	g_atomic_int_set(&mm.refuse_create, 1);
	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	new_modem();
	start(1);
	await("ims: Start Connection 1 refused", 1, 5000);
	start(2);
	await("ims: Connection Changed 2: 2001:db8::1", 1, 5000);
}

/* Two Starts for the same APN and IP type before the bearer is created
 * share a connection, connected when the bearer comes. */
static void two_starts(void)
{
	struct start *a, *b;

	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	new_modem();
	a = start(1);
	b = start(2);
	await("ims: Start Connection 1: opened", 1, 5000);
	await("ims: Start Connection 2: opened", 1, 5000);
	await("ims: Connection Changed", 1, 5000);
	spin(500);
	stop(a);
	stop(b);
	await("mm: Disconnect Bearer/0", 1, 5000);
	spin(500);
	note("step: ModemManager exits");
	in_fake(fake_down, TIDY);
	spin(1500);
	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	await("log: New ModemManager QRTR modem detected", 1, 5000);
	start(3);
	await("ims: Connection Changed 3: 2001:db8::1", 1, 5000);
}

/* A modem that is not the QRTR one removed while 81voltd has none. */
static void no_qrtr(void)
{
	in_fake(fake_up, GUINT_TO_POINTER(0));
	new_modem();
	note("step: ModemManager exits");
	in_fake(fake_down, ABRUPT);
	spin(1500);
	in_fake(fake_up, GUINT_TO_POINTER(QRTR));
	await("log: New ModemManager QRTR modem detected", 1, 5000);
	start(1);
	await("ims: Connection Changed 1: 2001:db8::1", 1, 5000);
}

static const struct {
	const char *name;
	void (*run)(void);
} scenarios[] = {
	{ "vanish", vanish },
	{ "vanish-active", vanish_active },
	{ "bearer-deleted", bearer_deleted },
	{ "refused", refused },
	{ "create-refused", create_refused },
	{ "two-starts", two_starts },
	{ "no-qrtr", no_qrtr },
};

int main(int argc, char **argv)
{
	const char *bus = g_getenv("DBUS_SESSION_BUS_ADDRESS");
	guint i;

	if (argc != 2)
		fail("usage: harness <scenario>");
	if (bus == NULL)
		fail("no bus: run it under dbus-run-session");
	/* 81voltd takes the system bus; the fake's is the same. */
	g_setenv("DBUS_SYSTEM_BUS_ADDRESS", bus, TRUE);
	t0 = g_get_monotonic_time();
	notes = g_ptr_array_new();
	g_log_set_default_handler(on_log, NULL);
	g_set_printerr_handler(on_printerr);
	mm.ctx = g_main_context_new();
	g_thread_new("modemmanager", fake_thread, NULL);
	g_timeout_add(10, tick, NULL);
	for (i = 0; i < G_N_ELEMENTS(scenarios); i++) {
		if (strcmp(argv[1], scenarios[i].name) == 0) {
			scenarios[i].run();
			note("step: done");
			printf("PASS %s\n", argv[1]);
			return 0;
		}
	}
	fail("no scenario %s", argv[1]);
}

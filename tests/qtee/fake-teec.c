// MinkTEEC with QTEE and the PKCS#11 TA behind it, as tests/qtee-test.py
// plays them for qtee-smoke. QTEE_FAKE says what goes wrong: nocontext (no
// QTEE), nota (no such TA), refused (QTEE refuses the TA), dead (the TA
// dies in the ping), badrc (the TA refuses the ping), short (its version
// comes back short); anything else, nothing. The TA checks the ping as
// OP-TEE's pkcs11 TA does (entry_ping). Each call is written to the file
// QTEE_FAKE_LOG names, one line each.
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <tee_client_api.h>

#define PKCS11_CKR_ARGUMENTS_BAD 0x7

static const TEEC_UUID pkcs11_ta = {
	0xfd02c9da, 0x306c, 0x48c7, { 0xa4, 0x9c, 0xbb, 0xd8, 0x27, 0xae, 0x86, 0xee }
};

static int fake(const char *what)
{
	const char *s = getenv("QTEE_FAKE");
	return s && strcmp(s, what) == 0;
}

static void logf_(const char *fmt, ...)
{
	const char *path = getenv("QTEE_FAKE_LOG");
	FILE *f;
	va_list ap;

	if (!path || !(f = fopen(path, "a")))
		return;
	va_start(ap, fmt);
	vfprintf(f, fmt, ap);
	va_end(ap);
	fputc('\n', f);
	fclose(f);
}

TEEC_Result TEEC_InitializeContext(const char *name, TEEC_Context *context)
{
	logf_("init %s", name ? name : "-");
	if (fake("nocontext"))
		return TEEC_ERROR_COMMUNICATION;
	context->open = 1;
	return TEEC_SUCCESS;
}

void TEEC_FinalizeContext(TEEC_Context *context)
{
	logf_("finalize %d", context->open);
	context->open = 0;
}

TEEC_Result TEEC_OpenSession(TEEC_Context *context, TEEC_Session *session, const TEEC_UUID *destination,
			     uint32_t connection_method, const void *connection_data, TEEC_Operation *operation,
			     uint32_t *return_origin)
{
	int ta = memcmp(destination, &pkcs11_ta, sizeof(pkcs11_ta)) == 0;

	logf_("open %s login=%u data=%d op=%d", ta ? "pkcs11" : "other", connection_method, connection_data != NULL,
	      operation != NULL);
	*return_origin = TEEC_ORIGIN_TEE;
	if (!context->open || !ta || fake("nota"))
		return TEEC_ERROR_ITEM_NOT_FOUND;
	if (fake("refused"))
		return TEEC_ERROR_ACCESS_DENIED;
	session->ctx = context;
	return TEEC_SUCCESS;
}

void TEEC_CloseSession(TEEC_Session *session)
{
	logf_("close %d", session->ctx != NULL);
	session->ctx = NULL;
}

TEEC_Result TEEC_InvokeCommand(TEEC_Session *session, uint32_t command_id, TEEC_Operation *operation,
			       uint32_t *return_origin)
{
	const uint32_t want = TEEC_PARAM_TYPES(TEEC_MEMREF_TEMP_INOUT, TEEC_NONE, TEEC_MEMREF_TEMP_OUTPUT, TEEC_NONE);
	const uint32_t version[] = { 0, 1, 0 };
	TEEC_TempMemoryReference *ctrl = &operation->params[0].tmpref, *out = &operation->params[2].tmpref;
	uint32_t in = ctrl->buffer && ctrl->size >= 4 ? *(uint32_t *)ctrl->buffer : 0xffffffff;
	uint32_t rc = 0;

	logf_("invoke %u types=0x%x ctrl=%zu:%u out=%zu started=%u", command_id, operation->paramTypes, ctrl->size, in,
	      out->size, operation->started);
	*return_origin = TEEC_ORIGIN_TRUSTED_APP;
	if (!session->ctx)
		return TEEC_ERROR_COMMUNICATION;
	if (fake("dead"))
		return TEEC_ERROR_TARGET_DEAD;
	if ((operation->paramTypes & 0xf) != TEEC_MEMREF_TEMP_INOUT || ctrl->size < 4)
		return TEEC_ERROR_BAD_PARAMETERS;
	if (command_id != 0 || operation->paramTypes != want || ctrl->size != 4 || out->size != sizeof(version) ||
	    fake("badrc"))
		rc = PKCS11_CKR_ARGUMENTS_BAD;
	else if (fake("short"))
		out->size = 8;
	else
		memcpy(out->buffer, version, sizeof(version));
	memcpy(ctrl->buffer, &rc, sizeof(rc));
	ctrl->size = sizeof(rc);
	*return_origin = TEEC_ORIGIN_API;
	return TEEC_SUCCESS;
}

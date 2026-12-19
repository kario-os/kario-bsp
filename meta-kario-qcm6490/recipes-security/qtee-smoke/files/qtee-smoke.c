// qtee-smoke: QTEE's first check on a QCM6490 board, through MinkTEEC,
// minkipc's GlobalPlatform TEE Client API: a session with the PKCS#11 TA
// (Qualcomm's build of OP-TEE's, test-signed in minkipc's ta/<SoC>/) and
// its PKCS11_CMD_PING, which answers with the TA's version.
//
//	qtee-smoke
//
// The exit status says how far it got: 0 the TA answered; 3 no context
// (MinkTEEC reached no QTEE: no /dev/tee0, or qcomtee did not bind); 4 no
// session (the TA was not found or not loaded: qtee_supplicant loads it
// from /lib/qtee-tas, and QTEE refuses a test-signed TA on a fused
// device); 5 the TA did not answer as OP-TEE's pkcs11 TA does; 2 usage.
// A bring-up tool, in no image (kario-bsp's README, "QTEE").
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <tee_client_api.h>

// OP-TEE's ta/pkcs11/include/pkcs11_ta.h: PKCS11_TA_UUID and
// PKCS11_CMD_PING, whose control buffer (memref 0, 32 bits) goes in as 0
// and comes back as the TA's return code, its version (memref 2) three
// 32-bit numbers. The TA checks the parameter types and both sizes.
static const TEEC_UUID pkcs11_ta = {
	0xfd02c9da, 0x306c, 0x48c7, { 0xa4, 0x9c, 0xbb, 0xd8, 0x27, 0xae, 0x86, 0xee }
};
#define PKCS11_CMD_PING 0
#define PKCS11_CKR_OK 0

static const char *origin_name(uint32_t origin)
{
	switch (origin) {
	case TEEC_ORIGIN_API:
		return "the client library";
	case TEEC_ORIGIN_COMMS:
		return "the way to QTEE";
	case TEEC_ORIGIN_TEE:
		return "QTEE";
	case TEEC_ORIGIN_TRUSTED_APP:
		return "the TA";
	}
	return "an unknown origin";
}

int main(int argc, char **argv)
{
	TEEC_Context ctx;
	TEEC_Session sess;
	TEEC_Operation op;
	TEEC_Result r;
	uint32_t origin = 0, ctrl = 0, version[3] = { 0 };

	if (argc > 1) {
		fprintf(stderr, "usage: %s\n", argv[0]);
		return 2;
	}
	memset(&ctx, 0, sizeof(ctx));
	r = TEEC_InitializeContext(NULL, &ctx);
	if (r != TEEC_SUCCESS) {
		printf("qtee-smoke: no context: MinkTEEC reached no QTEE (0x%08x; /dev/tee0, qcomtee in dmesg)\n", r);
		return 3;
	}
	memset(&sess, 0, sizeof(sess));
	r = TEEC_OpenSession(&ctx, &sess, &pkcs11_ta, TEEC_LOGIN_PUBLIC, NULL, NULL, &origin);
	if (r != TEEC_SUCCESS) {
		printf("qtee-smoke: no session with the PKCS#11 TA: 0x%08x from %s%s\n", r, origin_name(origin),
		       r == TEEC_ERROR_ITEM_NOT_FOUND ? " (not found: /lib/qtee-tas, qtee_supplicant's log)" : "");
		TEEC_FinalizeContext(&ctx);
		return 4;
	}
	memset(&op, 0, sizeof(op));
	op.paramTypes = TEEC_PARAM_TYPES(TEEC_MEMREF_TEMP_INOUT, TEEC_NONE, TEEC_MEMREF_TEMP_OUTPUT, TEEC_NONE);
	op.params[0].tmpref.buffer = &ctrl;
	op.params[0].tmpref.size = sizeof(ctrl);
	op.params[2].tmpref.buffer = version;
	op.params[2].tmpref.size = sizeof(version);
	origin = 0;
	r = TEEC_InvokeCommand(&sess, PKCS11_CMD_PING, &op, &origin);
	TEEC_CloseSession(&sess);
	TEEC_FinalizeContext(&ctx);
	if (r != TEEC_SUCCESS) {
		printf("qtee-smoke: the PKCS#11 TA's ping failed: 0x%08x from %s\n", r, origin_name(origin));
		return 5;
	}
	if (op.params[0].tmpref.size != sizeof(ctrl) || ctrl != PKCS11_CKR_OK) {
		printf("qtee-smoke: the PKCS#11 TA refused the ping: return code 0x%08x (%zu bytes)\n", ctrl,
		       op.params[0].tmpref.size);
		return 5;
	}
	if (op.params[2].tmpref.size != sizeof(version)) {
		printf("qtee-smoke: the PKCS#11 TA's version is %zu bytes, not %zu\n", op.params[2].tmpref.size,
		       sizeof(version));
		return 5;
	}
	printf("qtee-smoke: the PKCS#11 TA %u.%u.%u answers through MinkTEEC and QTEE\n", version[0], version[1],
	       version[2]);
	return 0;
}

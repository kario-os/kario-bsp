/*
 * Drives the kernel's qcom_smp2p_intr() (smp2p-test.py) for one inbound
 * entry, as the modem's "master-kernel" on the OnePlus 6T: each step
 * changes the remote's smem item and raises the interrupt, and the line
 * printed names the bits whose rising-edge handler ran.
 *     harness [--no-ssr-ack] step...
 * A step is set:N or clear:N (the remote sets or clears bit N), irq (an
 * interrupt with nothing changed) or restart (the remote has restarted:
 * it toggles its restart-done flag, its bits as they are).
 */
#include <stdlib.h>

#include "fake-kernel.h"

struct qcom_smp2p;

static int kicks;

static void qcom_smp2p_kick(struct qcom_smp2p *smp2p)
{
	(void)smp2p;
	kicks++;
}

#include SMP2P_C

static struct smp2p_smem_item remote;
static struct smp2p_smem_item local;
static struct qcom_smp2p smp2p;
static struct smp2p_entry entry = { .name = "master-kernel" };
static char edges[512];

void *qcom_smem_get(unsigned int host, unsigned int item, size_t *size)
{
	(void)host;
	(void)item;
	*size = sizeof(remote);
	return &remote;
}

unsigned int irq_find_mapping(struct irq_domain *domain, int hwirq)
{
	(void)domain;
	return 100 + hwirq;
}

void handle_nested_irq(unsigned int irq)
{
	size_t n = strlen(edges);

	snprintf(edges + n, sizeof(edges) - n, " %u", irq - 100);
}

static void setup(bool ssr_ack)
{
	int i;

	remote.magic = SMP2P_MAGIC;
	remote.version = 2;
	remote.features = ssr_ack ? SMP2P_FEATURE_SSR_ACK : 0;
	remote.total_entries = SMP2P_MAX_ENTRY;
	remote.valid_entries = 1;
	strcpy((char *)remote.entries[0].name, "master-kernel");

	local.magic = SMP2P_MAGIC;
	local.version = 2;
	local.features = SMP2P_ALL_FEATURES;
	local.total_entries = SMP2P_MAX_ENTRY;

	smp2p.out = &local;
	smp2p.inbound.next = smp2p.inbound.prev = &entry.node;
	entry.node.next = entry.node.prev = &smp2p.inbound;
	smp2p.outbound.next = smp2p.outbound.prev = &smp2p.outbound;
	entry.smp2p = &smp2p;
	for (i = 0; i < 4; i++) {
		entry.irq_enabled[0] |= 1UL << i;
		entry.irq_rising[0] |= 1UL << i;
	}
}

int main(int argc, char **argv)
{
	bool ssr_ack = true;
	int i = 1;

	if (argc > 1 && !strcmp(argv[1], "--no-ssr-ack")) {
		ssr_ack = false;
		i++;
	}
	setup(ssr_ack);
	for (; i < argc; i++) {
		const char *s = argv[i];

		edges[0] = '\0';
		if (!strncmp(s, "set:", 4))
			remote.entries[0].value |= BIT(atoi(s + 4));
		else if (!strncmp(s, "clear:", 6))
			remote.entries[0].value &= ~BIT(atoi(s + 6));
		else if (!strcmp(s, "restart"))
			remote.flags ^= BIT(SMP2P_FLAGS_RESTART_DONE_BIT);
		else if (strcmp(s, "irq")) {
			fprintf(stderr, "harness: unknown step %s\n", s);
			return 2;
		}
		qcom_smp2p_intr(0, &smp2p);
		printf("%s: edges%s; ssr_ack %d\n", s, edges[0] ? edges : " -", smp2p.ssr_ack);
	}
	return 0;
}

/* What tests/smp2p/smp2p.c takes from the kernel. */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int spinlock_t;
typedef int irqreturn_t;

#define IRQ_HANDLED 1
#define __packed __attribute__((packed))
#define BIT(n) (1U << (n))
#define BITS_PER_LONG (8 * (int)sizeof(long))
#define DECLARE_BITMAP(name, bits) unsigned long name[((bits) + BITS_PER_LONG - 1) / BITS_PER_LONG]

struct device;
struct irq_domain;
struct qcom_smem_state;
struct regmap;
struct mbox_chan;
struct mbox_client {
	int unused;
};

struct list_head {
	struct list_head *next, *prev;
};

#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define list_for_each_entry(pos, head, member)                                   \
	for (pos = container_of((head)->next, __typeof__(*pos), member);         \
	     &pos->member != (head);                                             \
	     pos = container_of(pos->member.next, __typeof__(*pos), member))

static inline int test_bit(int nr, const unsigned long *addr)
{
	return (addr[nr / BITS_PER_LONG] >> (nr % BITS_PER_LONG)) & 1;
}

#define for_each_set_bit(bit, addr, size) \
	for ((bit) = 0; (bit) < (size); (bit)++) \
		if (test_bit((bit), (addr)))

#define readl(p) (*(volatile u32 *)(p))
#define IS_ERR(p) ((p) == NULL)
#define dev_err(dev, ...) fprintf(stderr, __VA_ARGS__)

#define trace_smp2p_ssr_ack(dev) do { } while (0)
#define trace_smp2p_negotiate(dev, features) do { } while (0)
#define trace_smp2p_notify_in(entry, status, val) do { } while (0)

/* The harness's: the remote's smem item, and the handlers of the bits. */
void *qcom_smem_get(unsigned int host, unsigned int item, size_t *size);
unsigned int irq_find_mapping(struct irq_domain *domain, int hwirq);
void handle_nested_irq(unsigned int irq);

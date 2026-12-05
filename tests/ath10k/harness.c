/* Prints the VHT capability ath10k_create_vht_cap() makes of a firmware
 * word, for hardware with and without 160 MHz rates:
 *     harness <vht_cap_info> <vht160_mcs_rx_highest> <vht160_mcs_tx_highest>
 */
#include <stdio.h>
#include <stdlib.h>

#include "fake-kernel.h"

struct ieee80211_sta_vht_cap ath10k_create_vht_cap_of(struct ath10k *ar);

int main(int argc, char **argv)
{
	struct ath10k ar = { .num_rf_chains = 2, .cfg_tx_chainmask = 3 };
	struct ieee80211_sta_vht_cap c;

	if (argc != 4) {
		fprintf(stderr, "usage: harness <vht_cap_info> <rx_highest> <tx_highest>\n");
		return 2;
	}
	ar.vht_cap_info = strtoul(argv[1], NULL, 0);
	ar.hw_params.vht160_mcs_rx_highest = atoi(argv[2]);
	ar.hw_params.vht160_mcs_tx_highest = atoi(argv[3]);
	c = ath10k_create_vht_cap_of(&ar);
	printf("cap 0x%08x width %u ext_nss %u rx_highest %u tx_highest %u\n", c.cap,
	       (c.cap & IEEE80211_VHT_CAP_SUPP_CHAN_WIDTH_MASK) >> 2,
	       (c.cap & IEEE80211_VHT_CAP_EXT_NSS_BW_MASK) >> 30,
	       c.vht_mcs.rx_highest, c.vht_mcs.tx_highest);
	return 0;
}

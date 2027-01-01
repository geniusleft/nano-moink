#ifndef MOINK_BOOT_CARD_H
#define MOINK_BOOT_CARD_H

#include <stdbool.h>

/* 初始化就绪后调用一次；失败返回非0，不补刷、不重试。 */
int boot_card_show(void);

/* 候选须先通过store完整原CRC校验；仅写scratch，底部白条不显示started。 */
int boot_wallpaper_show(int slot, bool *started);

#endif /* MOINK_BOOT_CARD_H */

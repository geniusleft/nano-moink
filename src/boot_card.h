#ifndef MOINK_BOOT_CARD_H
#define MOINK_BOOT_CARD_H

/* 初始化就绪后调用一次；失败返回非0，不补刷、不重试。 */
int boot_card_show(void);

#endif /* MOINK_BOOT_CARD_H */

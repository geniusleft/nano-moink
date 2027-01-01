#ifndef MOINK_LOCAL_RULE_H
#define MOINK_LOCAL_RULE_H

/* 仅在首图及收尾成功后调用一次；displayed_slot为成功首图逻辑槽，默认图传-1。
   游标只留RAM，失败有日志，不自动重试创建。 */
int local_rule_start(int displayed_slot);

#endif /* MOINK_LOCAL_RULE_H */

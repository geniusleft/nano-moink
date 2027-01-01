#ifndef MOINK_LOCAL_RULE_H
#define MOINK_LOCAL_RULE_H

/* 仅在首图显示及收尾成功后调用一次；失败有日志，不自动重试创建。 */
int local_rule_start(void);

#endif /* MOINK_LOCAL_RULE_H */

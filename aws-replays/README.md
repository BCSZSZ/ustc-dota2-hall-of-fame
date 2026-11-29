# 常规比赛热力图（AWS 东京区）

选手页“常规比赛”栏的位置和眼位热力图在 AWS 上批量生成，不依赖本机。处理对象是 `site/data/position-stats.json` 里每名选手最近 100 场常规比赛（`matches` 字段：比赛 ID、号位、英雄 ID）。

## 流程

- **planner**（EventBridge，每小时第 5 分钟）：从网站读 `position-stats.json`，把还没处理的比赛放进 SQS（最旧的优先，录像最快被删），再给输入有变化的选手重建 `maps/{account_id}.json`。
- **worker**（SQS 触发，最多同时 2 个）：向 OpenDota 要录像地址（先用免费额度，额度用完再用付费 key）。
  - 没有地址就请 OpenDota 去取，3 小时后再试，最多请求 2 次。
  - 有地址就下载录像，存进 S3，用 odota/parser 解析，写入 `parsed/{match_id}.json`。内容是这场 10 个英雄各自的：
    - 三个时段（0–6、6–20、20 分钟后）的存活位置格子；
    - 插眼位置、每个眼的存活时间和是否被排，以及排掉对方的眼数；
    - 死亡时间、位置，以及死时 1200 码内有没有队友；
    - 10:00 的对线数据，以及和对位（同一路对面的核心对核心、辅助对辅助）的差值和线优结果；
    - 最终的团战和资源数字（参战率、拉野、神符、晕眩、肉山、开雾）；
    - 核心装备第一次购买的时间。
  - 眼位优先用 OpenDota 已有的解析，没有就用自己的解析。两者来自同一个 parser，结果相同。
  - 录像已被删（403/404/410）、多次没有地址或下载失败的比赛，交给 STRATZ。
- **stratz_job**（EventBridge，每小时第 35 分钟，不会并发）：
  - 给交过来的比赛按选手每 20 场一批，取 STRATZ 有的同类数据：分路和角色、每分钟正补和经济、死亡位置、出装、拉野、神符、排眼数和眼位（眼位优先用 OpenDota 的）。STRATZ 的每分钟经验和录像对不上，不用；它也没有眼的存活时间、单独被抓、参战率、晕眩和开雾。
  - 整局位置只请求 35 天内的比赛：STRATZ 也是靠 Valve 的录像重建的，录像删了就没有。
  - 再用 STRATZ 的眼位数量核对已解析的比赛，结果写入 `checks/wards.json`，不一致的打日志。
- 汇总 `maps/{account_id}.json` 按号位、阵营给出三个时段的位置格子、眼位和死亡格子，以及对线、视野、死亡、团战的场均（每项附带有数据的场次）；按英雄给出核心装备的购买时间。`maps/_benchmarks.json` 是全体选手合在一起的同英雄出装时间，用来对比。
- 网页直接读公开的 `maps/` 前缀（只有这个前缀公开，CORS 只允许本站和本机预览）。
- 提取的内容变了（`handlers.GAME_VERSION`）时，部署后用 `{"reparse": true}` 手动调用一次 planner：有存档录像的比赛直接从 S3 读录像重新解析（不再问 OpenDota），没有的交回 STRATZ。

S3 里的 `replays/` 存成 Glacier Instant Retrieval，180 天后自动删除。`parsed/`（每场 70–100 KB）3 年后自动删除，`maps/` 和 `checks/` 长期保留，`state/` 在比赛处理完后删除。

重试：没有录像地址请 OpenDota 去取 2 次（间隔 3 小时）；下载失败 1 小时后重试，共 4 次；解析不出英雄 6 小时后重试；处理时出错（OpenDota、S3、parser 报错）2 小时后重试，共 3 次。超过次数、或录像已被删（403/404/410）的比赛交给 STRATZ。STRATZ 每天试一次，3 次都没有数据就标为缺数据，之后每 30 天再试一次。

核心逻辑在仓库根目录的 `public_maps.py`，Lambda 的外层在 `handlers.py`，测试是 `tests/test_public_maps.py` 和 `tests/test_aws_replays.py`。

## 部署

需要 AWS CLI 的 `personal` profile（`aws sso login --profile personal`）和 Docker。

1. 把 token 存进 SSM（SecureString，只需一次；值从本机 `.env` 读，不进命令历史）：

   ```bash
   set -a; . ./.env; set +a
   aws --profile personal --region ap-northeast-1 ssm put-parameter --name /ustc-dota2/opendota-api-key --type SecureString --value "$OPENDOTA_API_KEY" --overwrite
   aws --profile personal --region ap-northeast-1 ssm put-parameter --name /ustc-dota2/stratz-token --type SecureString --value "$STRATZ_TOKEN" --overwrite
   ```

2. 第一次部署不带镜像，只建 S3、ECR 和 SQS：

   ```bash
   python3 aws-replays/render-template.py > /tmp/heatmaps.json
   aws --profile personal --region ap-northeast-1 cloudformation deploy --stack-name ustc-dota2-heatmaps \
     --template-file /tmp/heatmaps.json --capabilities CAPABILITY_IAM
   ```

3. 构建并推送镜像，用带 digest 的地址部署 Lambda。定时任务默认关闭（`SchedulesState=DISABLED`），先手动调用 planner 小批量试跑：

   ```bash
   repo=$(aws --profile personal --region ap-northeast-1 cloudformation describe-stacks --stack-name ustc-dota2-heatmaps \
     --query "Stacks[0].Outputs[?OutputKey=='RepositoryUri'].OutputValue" --output text)
   aws --profile personal --region ap-northeast-1 ecr get-login-password | docker login --username AWS --password-stdin "${repo%%/*}"
   docker build --platform linux/arm64 --provenance=false -f aws-replays/Dockerfile -t "$repo:latest" .
   docker push "$repo:latest"
   digest=$(aws --profile personal --region ap-northeast-1 ecr describe-images --repository-name "${repo#*/}" \
     --image-ids imageTag=latest --query 'imageDetails[0].imageDigest' --output text)
   aws --profile personal --region ap-northeast-1 cloudformation deploy --stack-name ustc-dota2-heatmaps \
     --template-file /tmp/heatmaps.json --capabilities CAPABILITY_IAM \
     --parameter-overrides ImageUri="$repo@$digest" MaxEnqueue=5
   ```

4. 试跑结果正常后，打开定时任务、恢复每小时 60 场：`--parameter-overrides ImageUri="$repo@$digest" MaxEnqueue=60 SchedulesState=ENABLED`。

模板由 `render-template.py` 生成，参数见模板。失败三次的 SQS 消息进死信队列（输出 `DeadLetterQueueUrl`）。

## 从 GitHub Actions 部署

`.github/workflows/heatmaps-aws.yml` 在 `aws-replays/`、`public_maps.py` 等文件改动后推到 main 时（或手动触发）运行：跑测试，在 arm64 机器上构建镜像并推到 ECR，用新镜像更新栈，其他参数保持原值。

它用的两个角色在单独的栈 `ustc-dota2-heatmaps-deploy` 里，由 `render-deploy-roles.py` 生成，通过账号里已有的 GitHub OIDC 身份提供方登录，不存长期密钥：

- `GitHubDeployRole`：只有本仓库 main 分支的工作流能用，只能往这个 ECR 仓库推镜像、更新 `ustc-dota2-heatmaps` 栈。
- `ExecutionRole`：只有 CloudFormation 能用，权限限定在名字以 `ustc-dota2-heatmaps-` 开头的资源上。它只能创建和修改 Lambda 的角色，而且必须带上 `FunctionBoundary` 权限边界。
- `FunctionBoundary`：Lambda 角色的权限上限，最多只能访问这个桶、这个队列、`/ustc-dota2/` 下的 SSM 参数和日志。所以就算有人通过 main 分支推送恶意模板，也拿不到账号里更多的权限。

部署角色栈之后，把它输出的 `FunctionBoundaryArn` 作为 `FunctionPermissionsBoundary` 参数部署一次 `ustc-dota2-heatmaps`，之后的部署会保留这个值。

```bash
repo=$(aws --profile personal --region ap-northeast-1 cloudformation describe-stacks --stack-name ustc-dota2-heatmaps \
  --query "Stacks[0].Outputs[?OutputKey=='RepositoryUri'].OutputValue" --output text)
python3 aws-replays/render-deploy-roles.py > /tmp/deploy-roles.json
aws --profile personal --region ap-northeast-1 cloudformation deploy --stack-name ustc-dota2-heatmaps-deploy \
  --template-file /tmp/deploy-roles.json --capabilities CAPABILITY_IAM --parameter-overrides RepositoryName="${repo#*/}"
```

把输出的 `GitHubDeployRoleArn` 和 `ExecutionRoleArn` 分别存为仓库变量 `AWS_HEATMAPS_ROLE_ARN` 和 `AWS_HEATMAPS_EXECUTION_ROLE_ARN`（Settings → Secrets and variables → Actions → Variables）。没设变量时工作流直接跳过。

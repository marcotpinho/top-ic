# AWS Batch campaign runbook

Runs thousands of independent single-thread search jobs (TOP-CC native and matched, SISR-TOP, optionally the TOP-ICC grid)
on AWS Batch, Graviton `c8g.8xlarge` (32 vCPU), 1 vCPU per job. Nothing here has been deployed or run against AWS yet:
everything below that touches AWS is for you to execute with your own account. Values in `{BRACES}` are yours to fill in.

## Design in one page

| Piece | Choice |
| --- | --- |
| Region | `us-east-2` (enforced by `cdk/top_icc_cdk/config.ts`) |
| Stacks | `{CAMPAIGN}-storage` (S3 bucket, ECR repo, cost budget) and `{CAMPAIGN}-compute` (Batch, IAM, logs). The compute stack needs the pushed image digest, so it is deployed second. |
| Compute | Two managed EC2 environments, `c8g.8xlarge` only, `minvCpus 0`: SPOT (`SPOT_PRICE_CAPACITY_OPTIMIZED`, `maxvCpus 992`, 31 hosts, the multiple of 32 closest to the intended 1000) and on-demand (`maxvCpus 64`, 2 hosts). One queue, spot first, on-demand second. On-demand is a bounded fallback, not a second full-size fleet: the total ceiling is spot + on-demand = 1056 vCPUs. ECS AL2023 arm64 AMI. |
| Network | Default VPC, all its public subnets (exactly 3, one per AZ of us-east-2, hex ids, no duplicates, passed in as `subnetIds`, never looked up), public IP requested in the launch template network interface (`AssociatePublicIpAddress`), no NAT gateway, security group without inbound rules, IMDSv2 required with hop limit 2 (containers, notably the entry point, can reach IMDS; the tradeoff is that any process in a container can also read the instance role credentials, which are the stock ECS ones). |
| Job | 1 vCPU, `jobMemoryMiB` MiB (`{PLACEHOLDER}`: 1792 until calibrated), timeout 900 s, up to 3 attempts. Exit codes 64 (commit mismatch), 65 (integrity or manifest error) and 66 (deterministic solver failure: wall guard, OOM kill) and a container-level `OutOfMemoryError` are never retried; spot reclaim (`Host EC2*`) and any other failure (exit 1) are retried. Rules are evaluated in order, first match wins. |
| Image | `linux/arm64`, pinned base image digest and Python packages, builds `cpp/build/top_icc` and `cpp/build/top_cc` (`make -C cpp`, no `-march=native`), SISR-TOP built at image build time, Chao instances included, every `FROM` carries `--platform=linux/arm64`, single-thread environment variables. The code commit is baked in (`/opt/topicc/REVISION`, env `IMAGE_COMMIT`, label `org.opencontainers.image.revision`) and is the image tag. |
| Time budget | Search budget 600 s wall (solver option). `WALL_GUARD_SECONDS=840` SIGTERMs the solver, 30 s later SIGKILL, leaving about 30 s of the 900 s timeout for the upload. SISR-TOP at 600 s has therefore a thinner margin than the TOP-ICC wide29 jobs had (1200 s timeout earlier). |

### IAM (minimal privilege)

* Job role (`JobRole`): `s3:GetObject` on `manifests|results/{CAMPAIGN}/*`; `s3:PutObject` on `results|failed/{CAMPAIGN}/*`; no delete; `s3:ListBucket` on the bucket without prefix condition (a missing key otherwise answers 403
  instead of 404, and the `s3:prefix` condition key does not apply to `HeadObject`). No other service.
* Execution role (`ExecutionRole`): inline policy, `ecr:GetAuthorizationToken` on `*` and the layer/image pull actions on this ECR repository only,
  `logs:CreateLogStream|PutLogEvents` on this log group only (no managed policy).
* Container instance role: the AWS managed `AmazonEC2ContainerServiceforEC2Role` (ECS agent, ECR pull, awslogs). It is broader than strictly
  necessary (ECR actions on `*`); narrowing it risks a first run that cannot start containers and was left for you to decide.
* Bucket policy: `WriteOnce` denies `PutObject` on `results|failed/*` without `If-None-Match`; the entry point always sends it. This policy is
  untested against a live bucket; if every job fails with `AccessDenied` on the first put, remove the statement first.

### Bucket layout and removal policy

```
manifests/{CAMPAIGN}/{COMMIT}/manifest-NNN.jsonl   inputs, uploaded by you
results/{CAMPAIGN}/{COMMIT}/{JOB_ID}/attempts/{ATTEMPT}/...   every file of one attempt (gzip), written once, never mixed with another attempt
results/{CAMPAIGN}/{COMMIT}/{JOB_ID}/_COMPLETE                 written last, first writer wins: attempt id, prefix and sha256 of every file of the winner
failed/{CAMPAIGN}/{COMMIT}/{JOB_ID}/{ATTEMPT}/...              failure record, log; never overwritten, kept apart
```

`{ATTEMPT}` is `<UTC time>-<AWS_BATCH_JOB_ID>-a<AWS_BATCH_JOB_ATTEMPT>-<8 hex>`, unique per Batch retry. There is no `tmp/` staging: each attempt
uploads straight into its own directory, so no two attempts can mix files, and `_COMPLETE` is the single commit point. An attempt that finds the marker
already written exits 0 and leaves its own directory, which is harmless: readers (collect, analysis) must use only the attempt named by `_COMPLETE`,
and the lifecycle rule expires the non-winning directories with everything else.

* The results bucket has `RemovalPolicy.RETAIN`: `cdk destroy` leaves it behind (stack deleted, bucket stays, auto-named). Delete it yourself when done.
* Lifecycle safety net: `results/` and `failed/` expire after `resultsExpirationDays` (30) days; `manifests/` is excluded from that and expires after 90 days. Collect results before that.
* The ECR repository is `DESTROY` with `emptyOnDelete`, so `cdk destroy` removes its images first (custom resource).

### Job semantics (entry point)

1. Reads line `AWS_BATCH_JOB_ARRAY_INDEX + INDEX_OFFSET` of `MANIFEST_KEY`.
2. Refuses (exit 64) unless row `commit` equals the image commit; also refuses (65) on a bad row hash, instance hash or solver binary hash.
3. Exits 0 at once if `results/.../{JOB_ID}/_COMPLETE` exists (resume). An unusable manifest row (index out of range, bad schema, wrong campaign) exits 65.
4. Runs the solver (single thread, CPU rlimit backstop, wall guard) and requires a non-empty result artifact.
5. Success: gzips text outputs, uploads every file with conditional puts to `results/.../{JOB_ID}/attempts/{ATTEMPT}/`, checks that each file exists there, then writes `_COMPLETE` last (conditional put, first writer wins; the loser exits 0).
   `job-info.json` records seed, instance hash, code commit, image digest, binary hashes, SISR revision, instance type, AZ, spot or on-demand, CPU model, visible CPUs,
   thread variables, `AWS_BATCH_JOB_ID`, attempt, wall/CPU seconds, peak RSS.
6. Failure: record under `failed/`, then a fixed exit code that never passes the solver's own code through: 64/65 integrity (not retried), 66 wall guard or OOM kill (not retried, deterministic),
   1 solver error, spot SIGTERM or no result (retried by Batch, max 3). A later success leaves the earlier failure records in place.

## Prerequisites (once)

* AWS account `{ACCOUNT_ID}` with admin rights for the deploy, a profile `{PROFILE}`, `aws` CLI v2, Node 20+, Docker with buildx (arm64 builds run natively on Apple Silicon, under QEMU otherwise).
* vCPU quotas in `us-east-2`: Service Quotas, EC2, "All Standard (A, C, D, H, I, M, R, T, Z) Spot Instance Requests" and "Running On-Demand Standard (A, C, D, H, I, M, R, T, Z) instances", each at least 1000 vCPUs for the full run (new accounts often start at 5 to 32). Request increases before launching. The two environments sum to at most 1056 vCPUs (992 spot + 64 on-demand), so the quotas may decide the real peak.
* Service-linked roles (skip if they exist): `aws iam create-service-linked-role --aws-service-name spot.amazonaws.com` and `batch.amazonaws.com`.
* The default VPC must exist. Collect its ids (read-only calls, your credentials):
  ```
  export AWS_PROFILE={PROFILE} AWS_REGION=us-east-2
  aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text
  aws ec2 describe-subnets --filters Name=default-for-az,Values=true --query 'Subnets[].[SubnetId,AvailabilityZone,MapPublicIpOnLaunch]' --output text
  ```
  Use exactly one subnet per AZ (three in us-east-2; the config check rejects other counts and duplicates, it cannot see AZs offline, so check the AZ column) and check `MapPublicIpOnLaunch` is `True` (hosts have no NAT gateway and need the public IP to pull the image and reach S3).
* Billing, once, as the payer account: Billing and Cost Management > Cost allocation tags > activate the user tags `Project` and `Campaign`. The budget filter
  `user:Campaign$...` and per-campaign cost reports see nothing until they are active (up to 24 hours).
* Bootstrap CDK once per account and region: `cd cdk && npm ci && npx cdk bootstrap aws://{ACCOUNT_ID}/us-east-2`.
* A checkout containing the gitignored `maps/chao/official/` and `baselines/sisr-top/` (the pinned SISR-TOP clone with `.git`, `source/`, `campaign.patch`).
* Commit everything first. The image is labelled and tagged with `HEAD`, and the manifest rows carry the same commit.

## Deploy

All commands from the repository root unless noted. `CAMPAIGN` must be 3 to 41 chars of `[a-z0-9-]`.

```
export CAMPAIGN=topicc-baselines-1 ACCOUNT={ACCOUNT_ID} REGION=us-east-2 AWS_PROFILE={PROFILE}
export VPC={VPC_ID} SUBNETS={SUBNET_A},{SUBNET_B},{SUBNET_C}
COMMIT=$(git rev-parse HEAD)
CTX="-c campaignId=$CAMPAIGN -c account=$ACCOUNT -c region=$REGION -c alertEmail={YOUR_EMAIL} -c jobMemoryMiB={MEMORY_MIB}"

# 1. bucket, ECR repository, budget alarm
(cd cdk && npx cdk deploy $CAMPAIGN-storage $CTX)
BUCKET=$(aws cloudformation describe-stacks --stack-name $CAMPAIGN-storage --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)
REPO=$(aws cloudformation describe-stacks --stack-name $CAMPAIGN-storage --query "Stacks[0].Outputs[?OutputKey=='RepositoryName'].OutputValue" --output text)

# 2. image (pushes to ECR; prints the digest and records results/manifests/$CAMPAIGN/build-info.json)
python scripts/aws_campaign/build_image.py --push --campaign-id $CAMPAIGN --repository $REPO --account $ACCOUNT \
  --maps-dir {PATH_TO}/maps/chao/official --sisr-dir {PATH_TO}/baselines/sisr-top
DIGEST=sha256:{DIGEST_PRINTED_ABOVE}

# 3. Batch environments, queue, job definition, roles
(cd cdk && npx cdk deploy $CAMPAIGN-compute $CTX -c vpcId=$VPC -c subnetIds=$SUBNETS -c imageDigest=$DIGEST)
```

`build_image.py --load` builds the same image into the local Docker store without AWS or a push, for a local smoke test.
`npx cdk diff` and `cdk synth --no-lookups` show the changes; synth never calls AWS when `vpcId` and `subnetIds` are given.
The config rejects the placeholder account `000000000000` and the placeholder email `you@example.com` (the `cdk.json` defaults) unless `-c offlineSynth=true` is passed.
Fully offline local synth, no credentials needed (placeholders accepted, ids are fake so CloudFormation-Validate prints warnings about id formats):
```
cd cdk && npx tsc --noEmit
AWS_SHARED_CREDENTIALS_FILE=/dev/null AWS_CONFIG_FILE=/dev/null AWS_ACCESS_KEY_ID= AWS_SECRET_ACCESS_KEY= AWS_PROFILE= \
  npx cdk synth --no-lookups --no-version-reporting -o /tmp/cdkout -c offlineSynth=true -c vpcId=vpc-0abc \
  -c subnetIds=subnet-0a1,subnet-0b2,subnet-0c3 -c imageDigest=sha256:$(printf 'a%.0s' $(seq 64))
```

## Generate the manifest and estimate the cost

```
python scripts/aws_campaign/make_manifest.py --campaign-id $CAMPAIGN --commit $COMMIT --out-dir results/manifests/$CAMPAIGN --dry-run   # estimate only
python scripts/aws_campaign/make_manifest.py --campaign-id $CAMPAIGN --commit $COMMIT --out-dir results/manifests/$CAMPAIGN
```

Defaults: the baselines campaign = TOP-CC native and TOP-CC matched (regime C0) on the first 252 instances of `scripts/chao-wide-priority-order.json`
(the manuscript cohort: 88/84/80 instances with 2/3/4 agents) at R/D in {0.05, 0.10, 0.25, 0.50}, plus SISR-TOP on the same 252 instances; seed 42; 600 s wall.
That is 2268 jobs, about 406 vCPU-hours, about 12.7 c8g.8xlarge-hours at full packing: roughly USD 16 on-demand or USD 6 spot at the `{PLACEHOLDER}` prices
(on-demand 1.27, spot 0.45 USD/h, to be confirmed on the AWS pricing page and the spot price history; override with `--price-on-demand/--price-spot`).
Retries, partly filled hosts and the 45 s per-job overhead (`{PLACEHOLDER}`) add to this; the output prints a 3-attempt worst case.
`--campaign topicc` adds the 5040-row TOP-ICC grid (5 regimes x 4 R/D x 252). More than 10000 rows are split into several `manifest-NNN.jsonl` files (the array-job limit).

Only wall-clock budgets are supported (`budget_type: wall_seconds`).

Record mode of the TOP-ICC rows: `--record-mode {full,minimal}` (default `full`) sets it for all of them, and `--record-mode-for REGIME=MODE` (repeatable, regimes `C0 C1 C2 C3 Off`) overrides one regime. It is stored per row as `record_mode` and is part of the `job_id`. `minimal` writes only `record.json.gz` (no plots, README or run info); baseline rows are always `full`. Rows without the field mean `full`. The image must contain this change, so rebuild it before use.

## Run

```
aws s3 cp results/manifests/$CAMPAIGN/ s3://$BUCKET/manifests/$CAMPAIGN/$COMMIT/ --recursive --exclude '*' --include 'manifest-*.jsonl'
QUEUE=$(aws cloudformation describe-stacks --stack-name $CAMPAIGN-compute --query "Stacks[0].Outputs[?OutputKey=='QueueName'].OutputValue" --output text)
JOBDEF=$(aws cloudformation describe-stacks --stack-name $CAMPAIGN-compute --query "Stacks[0].Outputs[?OutputKey=='JobDefinitionArn'].OutputValue" --output text)
```

Pilot first (strongly advised: it calibrates `jobMemoryMiB` from `peak_rss_mb` and the real wall time per solver). Array jobs need size 2 or more. Use a pilot manifest with
`--instance-count 2 --budget 60` and a different `--campaign-id`, then redeploy compute with the calibrated memory.

Full run, one array job per manifest file (`N` = rows of that file, see `summary.json`):

```
aws batch submit-job --job-name $CAMPAIGN-000 --job-queue $QUEUE --job-definition $JOBDEF \
  --array-properties size={N} \
  --container-overrides "environment=[{name=MANIFEST_KEY,value=manifests/$CAMPAIGN/$COMMIT/manifest-000.jsonl}]"
```

Resume or retry after failures or an interrupted run: submit the same array again. Jobs with a `_COMPLETE` marker exit immediately, the rest run.
To rerun only a subset, set `INDEX_OFFSET` (environment override) and a smaller `size`.

## Monitor

```
aws batch describe-jobs --jobs {ARRAY_JOB_ID} --query 'jobs[0].arrayProperties.statusSummary'   # per-state counts of the children
aws batch list-jobs --job-queue $QUEUE --array-job-id {ARRAY_JOB_ID} --job-status FAILED
aws logs tail $(aws cloudformation describe-stacks --stack-name $CAMPAIGN-compute --query "Stacks[0].Outputs[?OutputKey=='LogGroupName'].OutputValue" --output text) --follow
aws s3 ls s3://$BUCKET/results/$CAMPAIGN/$COMMIT/ --recursive | grep -c _COMPLETE      # finished jobs
aws s3 ls s3://$BUCKET/failed/$CAMPAIGN/$COMMIT/ --recursive | grep -c failure.json    # failed attempts
```

Check in the first minutes that hosts started (`aws ec2 describe-instances --filters Name=tag:Campaign,Values=$CAMPAIGN`), that
`job-info.json` of a completed job shows `instance_type c8g.8xlarge`, `visible_cpus` and the expected `purchase_option`, and that Spot capacity is being found.
The monthly budget alert (`budgetAlertUsd`, default 100 USD) emails at 50/80/100 percent of actual and 100 percent of forecast spend; it only alerts and never stops spending (the only real cap is `maxvCpus` plus your own monitoring).

## Collect

```
aws s3 sync s3://$BUCKET/results/$CAMPAIGN/$COMMIT/ results/aws/$CAMPAIGN/$COMMIT/
aws s3 sync s3://$BUCKET/failed/$CAMPAIGN/$COMMIT/  results/aws/$CAMPAIGN/failed/$COMMIT/
```

Completed jobs are the job ids whose directory contains `_COMPLETE`; compare with the manifest ids (`job_id` column) to list missing jobs.
The result of a job is exactly the attempt directory named by `prefix`/`attempt_id` in its `_COMPLETE`, and the files listed there with the recorded sha256
(of the stored, gzip-compressed bytes); ignore every other directory under `attempts/` (attempts that lost the marker race; the sync copies them, they are harmless).
Result files are gzip-compressed (`result.json.gz`, `run.log.gz`, ...).

## Teardown

```
# 1. collect everything first; results/ and failed/ expire after 30 days, manifests/ after 90
# 2. drain: stop new work, cancel/terminate active jobs, wait until the hosts are gone
aws batch update-job-queue --job-queue $QUEUE --state DISABLED
for S in SUBMITTED PENDING RUNNABLE; do for J in $(aws batch list-jobs --job-queue $QUEUE --job-status $S --query 'jobSummaryList[].jobId' --output text); do aws batch cancel-job --job-id $J --reason teardown; done; done
for J in $(aws batch list-jobs --job-queue $QUEUE --job-status RUNNING --query 'jobSummaryList[].jobId' --output text); do aws batch terminate-job --job-id $J --reason teardown; done
# 3. destroy compute: it needs the same -c context flags as the deploy (config validation runs on every command), including the digest
(cd cdk && npx cdk destroy $CAMPAIGN-compute $CTX -c vpcId=$VPC -c subnetIds=$SUBNETS -c imageDigest=$DIGEST)
# 4. destroy storage (emptyOnDelete removes the ECR images, then the repository; the budget goes too); the results bucket is RETAINED
(cd cdk && npx cdk destroy $CAMPAIGN-storage $CTX)
# 5. when the results are safely stored elsewhere
aws s3 rb s3://$BUCKET --force
```

Hosts scale to 0 vCPUs when the queue is empty, so idle cost is zero. Destroying the storage stack removes the bucket policy (`WriteOnce`, TLS-only) of the
retained bucket along with the stack, leaving a plain bucket: collect and delete it promptly. A deleted compute environment cannot run jobs, hence the drain first.

## Local test without AWS

```
export STORE_DIR=/tmp/store CAMPAIGN_ID=t1 MANIFEST_KEY=manifests/t1/manifest-000.jsonl AWS_BATCH_JOB_ARRAY_INDEX=0 IMAGE_COMMIT=$(git rev-parse HEAD)
python scripts/aws_campaign/make_manifest.py --campaign-id t1 --commit $IMAGE_COMMIT --campaign topicc --instance-ids p1.2.d --rd 0.5 --budget 5 --out-dir /tmp/store/manifests/t1
make -C cpp build/top_icc && shasum -a 256 cpp/build/top_icc > BINARY_SHA256     # outside the image, a hash file for the binary under test
python scripts/aws_campaign/entrypoint.py                                    # `python` must be on PATH; maps/ must be in the checkout
```

`STORE_DIR` replaces the bucket with a directory using the same keys; `AWS_BATCH_JOB_ATTEMPT` and `AWS_BATCH_JOB_ID` can be set to mimic retries (each run then writes a new `attempts/<id>/`).
A second run exits 0 with "_COMPLETE exists". A wrong `IMAGE_COMMIT` exits 64, an out-of-range `AWS_BATCH_JOB_ARRAY_INDEX` exits 65. Remove the local `BINARY_SHA256` afterwards.

## Known limits and open items

* The image was built locally (arm64, Colima) and one job of each baseline solver (TOP-CC native, TOP-CC matched, SISR-TOP, 20 s, `--cpus 1`) ran to `_COMPLETE` in `STORE_DIR` mode; a second run skipped. Observed: CPU/wall about 1.0, peak RSS about 121 MB (TOP-CC native). Not run in the container: TOP-ICC rows and `--build-arg` builds with a dirty tree.
  Build with `--maps-dir <repo>/maps/chao/official`; the image rebuilds the SISR-TOP solver itself (a host-built `source/build` is deleted first).
* Prices, memory per job (`jobMemoryMiB`) and per-job overhead are placeholders to calibrate in a pilot.
* Numba kernels (TOP-ICC rows) may JIT-compile in every job, since the image sets no on-disk cache; unmeasured.

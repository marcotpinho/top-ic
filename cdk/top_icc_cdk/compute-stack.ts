import { CfnOutput, RemovalPolicy, Stack, StackProps, Tags } from 'aws-cdk-lib';
import * as batch from 'aws-cdk-lib/aws-batch';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import * as ecr from 'aws-cdk-lib/aws-ecr';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Construct } from 'constructs';
import { CampaignConfig } from './config';

const THREAD_VARS = [
  'OMP_NUM_THREADS',
  'OPENBLAS_NUM_THREADS',
  'MKL_NUM_THREADS',
  'NUMBA_NUM_THREADS',
  'VECLIB_MAXIMUM_THREADS',
  'NUMEXPR_NUM_THREADS',
];

export interface ComputeStackProps extends StackProps {
  cfg: CampaignConfig;
  bucket: s3.IBucket;
  repository: ecr.IRepository;
}

interface EnvironmentOptions {
  name: string;
  type: 'SPOT' | 'EC2';
  allocationStrategy: string;
  maxvCpus: number;
}

export class ComputeStack extends Stack {
  constructor(scope: Construct, id: string, props: ComputeStackProps) {
    super(scope, id, props);
    const { cfg, bucket, repository } = props;
    if (!cfg.imageDigest || !cfg.vpcId) {
      throw new Error('imageDigest and vpcId are required for ComputeStack');
    }

    // Default VPC, public subnets, public IPs, no NAT gateway; no inbound rule at all.
    const securityGroup = new ec2.CfnSecurityGroup(this, 'NoInbound', {
      vpcId: cfg.vpcId,
      groupDescription: `${cfg.campaignId} batch hosts: egress only`,
    });

    const instanceRole = new iam.Role(this, 'InstanceRole', {
      assumedBy: new iam.ServicePrincipal('ec2.amazonaws.com'),
      // Standard ECS agent permissions, including the ECR pull of the job image and the awslogs driver.
      managedPolicies: [
        iam.ManagedPolicy.fromAwsManagedPolicyName('service-role/AmazonEC2ContainerServiceforEC2Role'),
      ],
    });
    const instanceProfile = new iam.CfnInstanceProfile(this, 'InstanceProfile', {
      roles: [instanceRole.roleName],
    });

    // Hop limit 2 lets containers reach IMDS through the ECS agent's bridge (the entry point reads instance metadata).
    // Tradeoff: any process in a container can then read the instance role credentials; the instance role is the stock
    // ECS one and the job images run only this repository's code.
    // The public IP is requested in the template's network interface (hosts have no NAT gateway); the security group
    // therefore belongs to that interface and is not repeated in the compute resources.
    const launchTemplate = new ec2.LaunchTemplate(this, 'Hosts', {
      httpTokens: ec2.LaunchTemplateHttpTokens.REQUIRED,
      httpPutResponseHopLimit: 2,
      associatePublicIpAddress: true,
      securityGroup: ec2.SecurityGroup.fromSecurityGroupId(this, 'NoInboundRef', securityGroup.attrGroupId),
    });
    // Instance and volume tag specifications, so the hosts and their EBS volumes carry the cost-allocation tags.
    Tags.of(launchTemplate).add('Project', 'topicc-campaign');
    Tags.of(launchTemplate).add('Campaign', cfg.campaignId);
    Tags.of(launchTemplate).add('Name', `${cfg.campaignId}-batch-host`);

    const tags = { Project: 'topicc-campaign', Campaign: cfg.campaignId };
    const environment = (options: EnvironmentOptions) =>
      new batch.CfnComputeEnvironment(this, `${options.name}Environment`, {
        type: 'MANAGED',
        state: 'ENABLED',
        computeResources: {
          type: options.type,
          allocationStrategy: options.allocationStrategy,
          minvCpus: 0,
          desiredvCpus: 0,
          maxvCpus: options.maxvCpus,
          instanceTypes: [cfg.instanceType],
          ec2Configuration: [{ imageType: 'ECS_AL2023' }],
          subnets: cfg.subnetIds,
          instanceRole: instanceProfile.attrArn,
          launchTemplate: {
            launchTemplateId: launchTemplate.launchTemplateId,
            version: launchTemplate.latestVersionNumber,
          },
          tags,
        },
      });
    const spotEnv = environment({
      name: 'Spot',
      type: 'SPOT',
      allocationStrategy: 'SPOT_PRICE_CAPACITY_OPTIMIZED',
      maxvCpus: cfg.spotMaxVcpus,
    });
    const onDemandEnv = environment({
      name: 'OnDemand',
      type: 'EC2',
      allocationStrategy: 'BEST_FIT_PROGRESSIVE',
      maxvCpus: cfg.onDemandMaxVcpus,
    });

    // One queue: spot first, on-demand when spot cannot place the job. On-demand is a small bounded fallback;
    // the total ceiling is spotMaxVcpus + onDemandMaxVcpus.
    const queue = new batch.CfnJobQueue(this, 'Queue', {
      priority: 1,
      state: 'ENABLED',
      computeEnvironmentOrder: [spotEnv, onDemandEnv].map((env, index) => ({
        order: index + 1,
        computeEnvironment: env.ref,
      })),
    });

    const campaign = cfg.campaignId;
    const jobRole = new iam.Role(this, 'JobRole', {
      assumedBy: new iam.ServicePrincipal('ecs-tasks.amazonaws.com'),
    });
    const objects = (prefix: string) => bucket.arnForObjects(`${prefix}/${campaign}/*`);
    jobRole.addToPolicy(
      new iam.PolicyStatement({
        sid: 'ReadManifestsAndOwnResults',
        actions: ['s3:GetObject'],
        resources: [objects('manifests'), objects('results')],
      }),
    );
    jobRole.addToPolicy(
      new iam.PolicyStatement({
        sid: 'WriteCampaignPrefixesOnly',
        actions: ['s3:PutObject'],
        resources: [objects('results'), objects('failed')],
      }),
    );
    // Without s3:ListBucket a missing key answers 403 instead of 404, so the completion-marker check would fail.
    // The condition key s3:prefix does not apply to HeadObject, hence no prefix condition; this exposes key names only.
    jobRole.addToPolicy(
      new iam.PolicyStatement({
        sid: 'MarkerCheck',
        actions: ['s3:ListBucket'],
        resources: [bucket.bucketArn],
      }),
    );

    const logGroup = new logs.LogGroup(this, 'Logs', {
      retention: logs.RetentionDays.ONE_WEEK,
      removalPolicy: RemovalPolicy.DESTROY,
    });

    // Inline replacement of AmazonECSTaskExecutionRolePolicy, scoped to this repository and this log group.
    const executionRole = new iam.Role(this, 'ExecutionRole', {
      assumedBy: new iam.ServicePrincipal('ecs-tasks.amazonaws.com'),
    });
    executionRole.addToPolicy(new iam.PolicyStatement({ sid: 'EcrToken', actions: ['ecr:GetAuthorizationToken'], resources: ['*'] }));
    executionRole.addToPolicy(
      new iam.PolicyStatement({
        sid: 'EcrPullThisRepository',
        actions: ['ecr:BatchCheckLayerAvailability', 'ecr:GetDownloadUrlForLayer', 'ecr:BatchGetImage'],
        resources: [repository.repositoryArn],
      }),
    );
    executionRole.addToPolicy(
      new iam.PolicyStatement({
        sid: 'LogsToThisGroup',
        actions: ['logs:CreateLogStream', 'logs:PutLogEvents'],
        resources: [logGroup.logGroupArn],
      }),
    );

    const variables: Record<string, string> = {
      BUCKET: bucket.bucketName,
      CAMPAIGN_ID: campaign,
      MANIFEST_KEY: 'unset', // overridden per submission (manifests/<campaign>/<commit>/manifest-NNN.jsonl)
      INDEX_OFFSET: '0',
      IMAGE_DIGEST: cfg.imageDigest,
      WALL_GUARD_SECONDS: String(cfg.wallGuardSeconds),
      KILL_GRACE_SECONDS: String(cfg.killGraceSeconds),
      ...Object.fromEntries(THREAD_VARS.map((name) => [name, '1'])),
    };

    const jobDefinition = new batch.CfnJobDefinition(this, 'Job', {
      type: 'container',
      platformCapabilities: ['EC2'],
      propagateTags: true,
      timeout: { attemptDurationSeconds: cfg.jobTimeoutSeconds },
      retryStrategy: {
        attempts: cfg.jobAttempts,
        // Evaluated in order, first match wins; a job matching no rule is not retried.
        // 64 commit mismatch, 65 integrity or manifest error, 66 deterministic solver failure (wall guard, OOM kill)
        // and a container-level OOM kill are never retried. Spot reclaim (Host EC2*) and any other failure are retried.
        evaluateOnExit: [
          { action: 'EXIT', onExitCode: '64' },
          { action: 'EXIT', onExitCode: '65' },
          { action: 'EXIT', onExitCode: '66' },
          { action: 'EXIT', onReason: 'OutOfMemoryError*' },
          { action: 'RETRY', onStatusReason: 'Host EC2*' },
          { action: 'RETRY', onReason: '*' },
        ],
      },
      containerProperties: {
        image: `${repository.repositoryUri}@${cfg.imageDigest}`,
        resourceRequirements: [
          { type: 'VCPU', value: '1' },
          { type: 'MEMORY', value: String(cfg.jobMemoryMiB) },
        ],
        environment: Object.entries(variables).map(([name, value]) => ({ name, value })),
        jobRoleArn: jobRole.roleArn,
        executionRoleArn: executionRole.roleArn,
        logConfiguration: {
          logDriver: 'awslogs',
          options: { 'awslogs-group': logGroup.logGroupName, 'awslogs-region': this.region },
        },
      },
    });

    new CfnOutput(this, 'QueueName', { value: queue.ref });
    new CfnOutput(this, 'JobDefinitionArn', { value: jobDefinition.ref });
    new CfnOutput(this, 'SpotEnvironmentName', { value: spotEnv.ref });
    new CfnOutput(this, 'OnDemandEnvironmentName', { value: onDemandEnv.ref });
    new CfnOutput(this, 'LogGroupName', { value: logGroup.logGroupName });
  }
}

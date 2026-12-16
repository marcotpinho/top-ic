import { CfnOutput, RemovalPolicy, Stack, StackProps } from 'aws-cdk-lib';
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
    if (!cfg.imageDigest) {
      throw new Error('imageDigest is required for ComputeStack');
    }

    const vpc = this.vpc(cfg);
    const securityGroup = new ec2.SecurityGroup(this, 'NoInbound', { vpc, allowAllOutbound: true });

    const instanceRole = new iam.Role(this, 'InstanceRole', {
      assumedBy: new iam.ServicePrincipal('ec2.amazonaws.com'),
      managedPolicies: [
        iam.ManagedPolicy.fromAwsManagedPolicyName('service-role/AmazonEC2ContainerServiceforEC2Role'),
      ],
    });
    const instanceProfile = new iam.CfnInstanceProfile(this, 'InstanceProfile', {
      roles: [instanceRole.roleName],
    });

    const launchTemplate = new ec2.LaunchTemplate(this, 'Hosts', {
      httpTokens: ec2.LaunchTemplateHttpTokens.REQUIRED,
      httpPutResponseHopLimit: 2,
    });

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
          subnets: vpc.publicSubnets.map((subnet) => subnet.subnetId),
          securityGroupIds: [securityGroup.securityGroupId],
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

    const queue = (name: string, environments: batch.CfnComputeEnvironment[]) =>
      new batch.CfnJobQueue(this, `${name}Queue`, {
        priority: 1,
        state: 'ENABLED',
        computeEnvironmentOrder: environments.map((env, index) => ({
          order: index + 1,
          computeEnvironment: env.ref,
        })),
      });
    const queueMain = queue('Main', [spotEnv, onDemandEnv]);
    const queueOnDemand = queue('OnDemandOnly', [onDemandEnv]);

    const jobRole = new iam.Role(this, 'JobRole', {
      assumedBy: new iam.ServicePrincipal('ecs-tasks.amazonaws.com'),
    });
    jobRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ['s3:GetObject'],
        resources: [bucket.arnForObjects(`jobs/${cfg.campaignId}/*`)],
      }),
    );
    jobRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ['s3:PutObject', 's3:AbortMultipartUpload'],
        resources: [bucket.arnForObjects(`raw/${cfg.campaignId}/*`)],
      }),
    );
    jobRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ['s3:ListBucket'],
        resources: [bucket.bucketArn],
        conditions: { StringLike: { 's3:prefix': [`raw/${cfg.campaignId}/*`] } },
      }),
    );

    const executionRole = new iam.Role(this, 'ExecutionRole', {
      assumedBy: new iam.ServicePrincipal('ecs-tasks.amazonaws.com'),
      managedPolicies: [
        iam.ManagedPolicy.fromAwsManagedPolicyName('service-role/AmazonECSTaskExecutionRolePolicy'),
      ],
    });

    const logGroup = new logs.LogGroup(this, 'Logs', {
      retention: logs.RetentionDays.ONE_WEEK,
      removalPolicy: RemovalPolicy.DESTROY,
    });

    const variables: Record<string, string> = {
      BUCKET: bucket.bucketName,
      CAMPAIGN_ID: cfg.campaignId,
      SUBMISSION: 'unset',
      INDEX_OFFSET: '0',
      ...Object.fromEntries(THREAD_VARS.map((name) => [name, '1'])),
    };

    const jobDefinition = new batch.CfnJobDefinition(this, 'Job', {
      type: 'container',
      platformCapabilities: ['EC2'],
      timeout: { attemptDurationSeconds: cfg.jobTimeoutSeconds },
      retryStrategy: {
        attempts: 4,
        evaluateOnExit: [
          { action: 'RETRY', onStatusReason: 'Host EC2*' },
          { action: 'EXIT', onReason: '*' },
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

    new CfnOutput(this, 'QueueMainArn', { value: queueMain.ref });
    new CfnOutput(this, 'QueueOnDemandArn', { value: queueOnDemand.ref });
    new CfnOutput(this, 'JobDefinitionArn', { value: jobDefinition.ref });
    new CfnOutput(this, 'SpotEnvironmentName', { value: spotEnv.ref });
    new CfnOutput(this, 'OnDemandEnvironmentName', { value: onDemandEnv.ref });
  }

  // `vpcId` skips the lookup so synth can run offline with the placeholder account.
  private vpc(cfg: CampaignConfig): ec2.IVpc {
    if (cfg.vpcId) {
      return ec2.Vpc.fromVpcAttributes(this, 'Vpc', {
        vpcId: cfg.vpcId,
        availabilityZones: ['a', 'b', 'c'].map((zone) => `${cfg.region}${zone}`),
        publicSubnetIds: ['a', 'b', 'c'].map((zone) => `subnet-placeholder-${zone}`),
      });
    }
    return ec2.Vpc.fromLookup(this, 'Vpc', { isDefault: true });
  }
}

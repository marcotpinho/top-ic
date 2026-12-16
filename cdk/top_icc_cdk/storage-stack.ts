import { CfnOutput, Duration, RemovalPolicy, Stack, StackProps } from 'aws-cdk-lib';
import * as budgets from 'aws-cdk-lib/aws-budgets';
import * as ecr from 'aws-cdk-lib/aws-ecr';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as s3 from 'aws-cdk-lib/aws-s3';
import { Construct } from 'constructs';
import { CampaignConfig } from './config';

export interface StorageStackProps extends StackProps {
  cfg: CampaignConfig;
}

export class StorageStack extends Stack {
  readonly bucket: s3.Bucket;
  readonly repository: ecr.Repository;

  constructor(scope: Construct, id: string, props: StorageStackProps) {
    super(scope, id, props);
    const { cfg } = props;

    // Key layout: manifests/ (inputs), results/<campaign>/<commit>/<job>/attempts/<attempt>/ plus the _COMPLETE marker, failed/ (records).
    this.bucket = new s3.Bucket(this, 'Results', {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: false,
      // The only resource that survives `cdk destroy`: the results are the product of the campaign.
      removalPolicy: RemovalPolicy.RETAIN,
      lifecycleRules: [
        // Safety net: collect results before this expires. Attempt directories that lost the _COMPLETE race expire with it.
        { id: 'expire-results', prefix: 'results/', expiration: Duration.days(cfg.resultsExpirationDays) },
        { id: 'expire-failed', prefix: 'failed/', expiration: Duration.days(cfg.resultsExpirationDays) },
        { id: 'expire-manifests', prefix: 'manifests/', expiration: Duration.days(90) },
        { id: 'abort-multipart', abortIncompleteMultipartUploadAfter: Duration.days(2) },
      ],
    });
    // Every job write is conditional (If-None-Match), so a result, marker or failure-record key is written once.
    this.bucket.addToResourcePolicy(
      new iam.PolicyStatement({
        sid: 'WriteOnce',
        effect: iam.Effect.DENY,
        principals: [new iam.AnyPrincipal()],
        actions: ['s3:PutObject'],
        resources: ['results/*', 'failed/*'].map((prefix) => this.bucket.arnForObjects(prefix)),
        conditions: { Null: { 's3:if-none-match': 'true' } },
      }),
    );

    this.repository = new ecr.Repository(this, 'Image', {
      imageScanOnPush: true,
      imageTagMutability: ecr.TagMutability.IMMUTABLE,
      // emptyOnDelete removes the images (custom resource) before the repository on `cdk destroy`.
      removalPolicy: RemovalPolicy.DESTROY,
      emptyOnDelete: true,
    });

    this.addBudget(cfg);

    new CfnOutput(this, 'BucketName', { value: this.bucket.bucketName });
    new CfnOutput(this, 'RepositoryName', { value: this.repository.repositoryName });
    new CfnOutput(this, 'RepositoryUri', { value: this.repository.repositoryUri });
  }

  private addBudget(cfg: CampaignConfig): void {
    const notification = (
      type: 'ACTUAL' | 'FORECASTED',
      threshold: number,
    ): budgets.CfnBudget.NotificationWithSubscribersProperty => ({
      notification: {
        comparisonOperator: 'GREATER_THAN',
        notificationType: type,
        threshold,
        thresholdType: 'PERCENTAGE',
      },
      subscribers: [{ subscriptionType: 'EMAIL', address: cfg.alertEmail }],
    });

    new budgets.CfnBudget(this, 'MonthlyBudget', {
      budget: {
        budgetType: 'COST',
        timeUnit: 'MONTHLY',
        // Alert only: a budget notification never stops spending.
        budgetLimit: { amount: cfg.budgetAlertUsd, unit: 'USD' },
        costFilters: { TagKeyValue: [`user:Campaign$${cfg.campaignId}`] },
      },
      notificationsWithSubscribers: [
        notification('ACTUAL', 50),
        notification('ACTUAL', 80),
        notification('ACTUAL', 100),
        notification('FORECASTED', 100),
      ],
    });
  }
}

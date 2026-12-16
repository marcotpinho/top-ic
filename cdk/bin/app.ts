import * as cdk from 'aws-cdk-lib';
import { ComputeStack } from '../top_icc_cdk/compute-stack';
import { loadConfig } from '../top_icc_cdk/config';
import { StorageStack } from '../top_icc_cdk/storage-stack';

const app = new cdk.App();
const cfg = loadConfig(app.node);
const env = { account: cfg.account, region: cfg.region };

const storage = new StorageStack(app, `${cfg.campaignId}-storage`, { cfg, env });

// The compute stack pins the image by digest, so it exists only once the image is pushed (-c imageDigest=...).
if (cfg.imageDigest) {
  const compute = new ComputeStack(app, `${cfg.campaignId}-compute`, {
    cfg,
    env,
    bucket: storage.bucket,
    repository: storage.repository,
  });
  compute.addStackDependency(storage);
}

cdk.Tags.of(app).add('Project', 'topicc-campaign');
cdk.Tags.of(app).add('Campaign', cfg.campaignId);

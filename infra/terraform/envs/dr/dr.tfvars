# DR standby in ap-south-2 (Hyderabad). Same sizes as prod, so a failover needs no resize.
env                    = "dr"
azs                    = ["ap-south-2a", "ap-south-2b", "ap-south-2c"]
vpc_cidr               = "10.60.0.0/16" # distinct from prod (10.50.0.0/16) so the VPCs can peer
db_instance_class      = "db.r7g.xlarge"
redis_node_type        = "cache.r7g.large"
mq_instance_type       = "mq.m5.large"
image_tag              = "REPLACE_WITH_RELEASE_SHA" # keep equal to prod; deploys update both
ecr_registry           = "REPLACE_WITH_ACCOUNT.dkr.ecr.ap-south-2.amazonaws.com"
partner_hostname       = "partner.tijori.ai"
origin_certificate_arn = "REPLACE_WITH_AP_SOUTH_2_ACM_ARN"
api_desired            = 3
api_max                = 12
standby                = true
primary_database_arn   = "REPLACE_WITH_PROD_DATABASE_ARN" # envs/prod: module.stack.database_arn
primary_kms_key_arns = {
  fields  = "REPLACE_WITH_PROD_FIELDS_KEY_ARN"  # C3 field encryption must decrypt after failover
  secrets = "REPLACE_WITH_PROD_SECRETS_KEY_ARN" # secret values copied by the key ceremony
}

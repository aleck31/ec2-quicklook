# EC2 QuickLook

A web tool that helps you quickly query EC2 instance information, including configuration, specifications, features, and monthly on-demand price for reference.

## Features

- 🔍 Query EC2 instance details and OD pricing
- 💾 EBS volume OD pricing
- 📊 Detailed instance specifications
- 💰 Price change indicators
- 📈 Instance price comparison (up to 8 instances)
- 🌐 Support for both AWS Global and China regions
- 🚀 Serverless deployment with AWS Chalice
- 📝 Swagger UI API documentation

## What is this project?

This is a demonstration project for [AWS Chalice](https://aws.github.io/chalice/), a microservice framework for writing serverless applications in Python. The project features a modern Vue.js frontend with Bootstrap-Vue components, RESTful backend APIs, and integrated Swagger UI for API documentation.

You can deploy it to the AWS cloud with a single command. No servers, containers, or storage resources are required for deployment.

## Architecture

- **Infrastructure**: AWS Lambda + API Gateway (managed by Chalice)
- **Database**: Amazon DynamoDB (app config, plus a daily snapshot of every region's instance types)
- **Instance type data**: the scheduled function `sync_instance_types` refreshes the snapshot daily at 00:00 UTC; API requests read only the snapshot, never the EC2 API
- **Frontend**: Vue.js with Bootstrap-Vue components
- **Backend**: Python with AWS Chalice framework
- **API Documentation**: Swagger UI

## File Structure

ec2-quicklook/
├── app.py               # Main application entry point
├── chalicelib/
│   ├── config.py         # Configuration management
│   ├── sdk.py            # AWS SDK integration
│   ├── utils.py          # Utility functions
│   ├── models.py         # Data models
│   ├── product/          # Product-related functionality
│   ├── swagger/          # Swagger UI integration
│   ├── webui/            # Web interface
│   └── static/           # Static assets
│      └── js/            # VUE JavaScript
└── tests/              # Test files

## Prerequisites

- [Python](https://www.python.org/downloads/) 3.14 (pinned in `.python-version`); Chalice deploys to the Lambda runtime matching the Python it runs under
- [AWS Chalice](https://aws.github.io/chalice/)
- [AWS Credentials](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html) (with appropriate permissions)

## Installation

1. Clone the repository:
```bash
git clone https://github.com/aleck31/ec2-quicklook.git
cd ec2-quicklook
```

2. Set up Python virtual environment:
```bash
python -m venv .venv

# Linux/Mac
source .venv/bin/activate

# Windows
.venv/Scripts/Activate.ps1
```

3. Install required dependencies:
```bash
pip install -r requirements-dev.txt  # runtime deps (requirements.txt, packaged into Lambda) plus chalice CLI and pytest
```

4. Create required AWS resources:
```bash
# Create resources (default --stage dev)
python create-resources.py
```

## Local Development

1. Run the application locally:
```bash
chalice local
```

2. Access the application:
- Main application: http://127.0.0.1:8000
- API documentation: http://127.0.0.1:8000/api/docs

## Deployment

Deploy to AWS:
```bash
chalice deploy

# Example output:
Updating lambda function: ec2-quicklook-dev
Updating rest API
Resources deployed:
  - Lambda ARN: arn:aws:lambda:us-east-1::function:ec2-quicklook-dev
  - Rest API URL: https://...execute-api.us-east-1.amazonaws.com/api/
```

After deployment, you can access:
- Main application: https://...execute-api.us-east-1.amazonaws.com/api/
- API documentation: https://...execute-api.us-east-1.amazonaws.com/api/docs

After the first deployment, fill the instance type snapshot once instead of waiting for the daily run:
```bash
chalice invoke --name sync_instance_types
```

## Environment Configuration

### Log Level

Log level is controlled by `ENV_LOG_LEVEL` environment variable in `.chalice/config.json`:

- CRITICAL
- ERROR
- WARNING
- INFO
- DEBUG
- NOTSET

Reference: [Python logging levels](https://docs.python.org/3/library/logging.html#levels)

### IAM Role Policy

You can customize the IAM role policy for your project:

- [AWS Chalice IAM Documentation](https://aws.github.io/chalice/topics/configfile#iam-policy-file)
- [AWS IAM Policy Documentation](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies.html)

## Troubleshooting

### Access Denied
If you encounter an "AccessDeniedException", ensure that the correct permissions are configured for the Lambda service role. Refer to `example/role_policy.json` to update the Lambda role permissions.

### AWS China Region
China-region instance data is fetched by the daily sync using [IAM outbound identity federation](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_outbound_cross_partition.html) instead of access keys: the sync function gets a short-lived token from STS (`sts:GetWebIdentityToken`, already in `policy-dev.json`) and exchanges it for temporary credentials of a role in the AWS China account. To set it up:
1. Enable outbound identity federation in the global account
2. In the AWS China account, add an OIDC provider for that account's token issuer (client ID `sts.amazonaws.com.cn`) and a role that trusts it, restricted to `sub` = the Lambda role ARN (`sync_instance_types` runs under the `api_handler` role, see `config.json`), with `ec2:DescribeInstanceTypes`
3. Set `CN_ROLE_ARN` in `config.json` to that role's ARN

### Local Development
Common issues and solutions:

1. **DynamoDB Connection**: Ensure your AWS credentials have DynamoDB access permissions
2. **API Gateway**: Local development uses a mock API Gateway, some features might behave differently
3. **Environment Variables**: Check `.chalice/config.json` for correct environment variable configuration

## License

This project is licensed under the MIT License - see the LICENSE file for details.

## Acknowledgments

- [AWS Chalice Tutorial](https://aws.github.io/chalice/tutorials/index.html) - Python Serverless Framework
- [AWS Pricing API](https://aws.amazon.com/aws-cost-management/aws-price-list-api/) - EC2 Pricing Information
- [Bootstrap-Vue](https://bootstrap-vue.org/) - Vue.js Implementation of Bootstrap
- [Swagger UI](https://swagger.io/tools/swagger-ui/) - API Documentation

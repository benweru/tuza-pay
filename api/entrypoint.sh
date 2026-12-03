#!/bin/sh
# Lambda sets the command to "lambda". Compose and ECS keep the normal command.
if [ "$1" = "lambda" ]; then
  exec python -m awslambdaric xmoney.lambda_app.handler
fi
exec "$@"

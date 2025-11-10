#!/usr/bin/env python3
"""Fix scheduler authentication by adding token to all HTTP calls"""

import re

file_path = "/opt/redmine-automation-microservice-v1/microservices/production-services/scheduling-service/main.py"

with open(file_path, 'r') as f:
    content = f.read()

# Pattern to find async functions that need fixing
# Find all places where we have "async with httpx.AsyncClient" without token setup
pattern = r'(async def \w+_job\(\):.*?try:\s+logger\.\w+\(.*?\)\s+)(async with httpx\.AsyncClient)'

def add_token_getter(match):
    prefix = match.group(1)
    async_client = match.group(2)

    # Skip if already has token getter
    if 'get_service_token' in prefix:
        return match.group(0)

    return f'{prefix}\n        token = await get_service_token()\n        if not token:\n            raise Exception("Failed to obtain service authentication token")\n\n        {async_client}'

# Apply replacement
content_fixed = re.sub(pattern, add_token_getter, content, flags=re.DOTALL)

# Now fix all headers that don't have Authorization
# Pattern: headers={"Content-Type": "application/json"}  -> add Authorization
content_fixed = re.sub(
    r'headers=\{"Content-Type": "application/json"\}',
    r'headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"}',
    content_fixed
)

# Save
with open(file_path, 'w') as f:
    f.write(content_fixed)

print("Fixed scheduler authentication!")

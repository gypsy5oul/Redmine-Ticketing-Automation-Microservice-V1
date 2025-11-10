# Kong Admin UI (Konga) Setup Guide

## Overview

Konga is a web-based UI for managing Kong API Gateway. It provides a visual interface to:
- View and manage Kong services
- Configure routes and plugins
- Monitor API traffic
- Manage consumers and authentication

## Access URLs

**Konga UI**: `http://YOUR_SERVER_IP:1337`
**Kong Admin API**: `http://YOUR_SERVER_IP:8444`
**Kong Proxy**: `http://YOUR_SERVER_IP:8000`

Replace `YOUR_SERVER_IP` with your actual server IP address.

---

## Initial Setup (First Time Only)

### Step 1: Access Konga

1. Open your browser and navigate to: `http://YOUR_SERVER_IP:1337`
2. You'll see the Konga welcome screen

### Step 2: Create Admin Account

On first launch, you need to create an admin account:

1. Click **"Create an Admin"** or **"Register"**
2. Fill in the details:
   - **Username**: `admin` (or your preferred username)
   - **Email**: `admin@yourdomain.com`
   - **Password**: Choose a strong password
   - **Confirm Password**: Re-enter password
3. Click **"Create Account"**

### Step 3: Login

1. After account creation, you'll be redirected to login page
2. Enter your credentials
3. Click **"Sign In"**

### Step 4: Add Kong Connection

1. After login, click **"Connections"** in the top menu
2. Click **"New Connection"** button
3. Fill in the Kong Admin API details:
   - **Name**: `Kong Gateway` (or any name you prefer)
   - **Kong Admin URL**: `http://kong-gateway:8444`
     - Note: Use `kong-gateway` (container name) not `localhost`
   - Click **"Create Connection"**
4. Click **"Activate"** on the connection you just created

---

## Using Konga

### View Services

1. Click **"Services"** in the left sidebar
2. You'll see all configured microservices:
   - auth-service
   - ticket-service
   - team-service
   - sla-service
   - workload-service
   - analytics-service
   - escalation-service
   - collaboration-service
   - integration-service
   - scheduling-service
   - project-service
   - notification-service ← NEW

### View Routes

1. Click **"Routes"** in the left sidebar
2. You'll see all API routes configured
3. Routes are organized by service

### View Plugins

1. Click **"Plugins"** in the left sidebar
2. You'll see global plugins:
   - Rate Limiting
   - CORS
   - HTTP Log
   - Prometheus

### Add New Service (Example)

If you need to add a new service:

1. Click **"Services"** → **"Add New Service"**
2. Fill in:
   - **Name**: `my-new-service`
   - **URL**: `http://my-service:8013`
3. Click **"Submit Service"**
4. Then add routes to the service

### Add Route to Service

1. Navigate to the service
2. Click **"Routes"** tab
3. Click **"Add Route"**
4. Fill in:
   - **Paths**: `/api/v1/myservice`
   - **Strip Path**: No
5. Click **"Submit Route"**

---

## Monitoring

### View Traffic

1. Click **"Dashboard"** to see overview
2. View request counts, response times
3. Monitor errors

### Health Checks

1. Click **"Health Checks"** in sidebar
2. View status of all upstream targets
3. Check which services are healthy

---

## Configuration Management

### Export Configuration

1. Click **"Snapshots"** in sidebar
2. Click **"Take Snapshot"**
3. Download configuration for backup

### Import Configuration

1. Click **"Snapshots"**
2. Click **"Restore Snapshot"**
3. Upload previously saved configuration

---

## Troubleshooting

### Cannot Connect to Kong

**Error**: "Could not connect to Kong Admin API"

**Solution**:
1. Verify Kong is running:
   ```bash
   docker ps | grep kong-gateway
   ```
2. Check Kong health:
   ```bash
   curl http://localhost:8444/status
   ```
3. In Konga connection settings, use:
   - URL: `http://kong-gateway:8444` (container name)
   - NOT: `http://localhost:8444`

### Konga Not Accessible

**Error**: Cannot access `http://SERVER_IP:1337`

**Solution**:
1. Check Konga is running:
   ```bash
   docker ps | grep konga-ui
   ```
2. Check Konga logs:
   ```bash
   docker logs konga-ui
   ```
3. Verify port 1337 is not blocked by firewall:
   ```bash
   sudo firewall-cmd --list-ports
   sudo firewall-cmd --add-port=1337/tcp --permanent
   sudo firewall-cmd --reload
   ```

### Database Connection Error

**Error**: "Database connection error"

**Solution**:
1. Verify kong-database is healthy:
   ```bash
   docker ps | grep kong-database
   ```
2. Check if konga database exists:
   ```bash
   docker exec kong-database psql -U kong -c "\l" | grep konga
   ```
3. If database doesn't exist, recreate it:
   ```bash
   docker exec kong-database psql -U kong -c "CREATE DATABASE konga;"
   ```

---

## Advanced Features

### API Analytics

1. Enable Prometheus plugin (already enabled globally)
2. View metrics at: `http://YOUR_SERVER_IP:8444/metrics`
3. Integrate with Grafana for visualization

### Rate Limiting

Current global rate limits:
- 100 requests per minute
- 2000 requests per hour

To modify:
1. Go to **Plugins** → Find **rate-limiting**
2. Edit configuration
3. Update limits as needed

### CORS Configuration

Current CORS allows:
- Origins: `http://localhost:3000`, `http://10.0.2.121:3000`
- Methods: GET, POST, PUT, DELETE, PATCH, OPTIONS

To add more origins:
1. Go to **Plugins** → Find **cors**
2. Edit **origins** array
3. Add your domain

---

## Security Recommendations

1. **Change Default Password**: Change the Konga admin password after first login
2. **Use HTTPS**: In production, configure Kong to use SSL/TLS
3. **Restrict Access**: Use firewall rules to limit who can access port 1337
4. **Regular Backups**: Take regular snapshots of Kong configuration
5. **Monitor Logs**: Regularly check Kong and Konga logs for suspicious activity

---

## Quick Reference

### Important URLs
```
Konga UI:          http://YOUR_SERVER_IP:1337
Kong Admin API:    http://YOUR_SERVER_IP:8444
Kong Proxy:        http://YOUR_SERVER_IP:8000
Kong Status:       http://YOUR_SERVER_IP:8444/status
Kong Metrics:      http://YOUR_SERVER_IP:8444/metrics
```

### Docker Commands
```bash
# View Konga logs
docker logs konga-ui

# Restart Konga
docker restart konga-ui

# Stop Konga
docker stop konga-ui

# Start Konga
docker start konga-ui

# Access Konga container
docker exec -it konga-ui sh
```

### Kong Admin API Examples
```bash
# List all services
curl http://localhost:8444/services

# List all routes
curl http://localhost:8444/routes

# List all plugins
curl http://localhost:8444/plugins

# Get Kong status
curl http://localhost:8444/status
```

---

## Support

For more information:
- Konga Documentation: https://github.com/pantsel/konga
- Kong Documentation: https://docs.konghq.com/
- API Gateway Config: `/api-gateway/kong-config.yml`

---

**Setup Date**: November 10, 2025
**Konga Version**: Latest
**Kong Version**: 3.4

# Konga UI Fix Guide - Complete Solution

## Problem

Konga UI (`pantsel/konga:0.14.9`) cannot connect to PostgreSQL 15 due to outdated PostgreSQL client library.

**Error:** "Database connection error" or Konga won't start

---

## ✅ SOLUTION 1: Downgrade PostgreSQL for Kong (RECOMMENDED)

### What Changed

`docker-compose.microservices.yml`:
```yaml
kong-database:
  image: postgres:13-alpine  # Changed from postgres:15-alpine
```

### Steps to Apply

```bash
cd /home/user/Redmine-Ticketing-Automation-Microservice-V1/microservices

# 1. Stop Kong services
docker-compose -f docker-compose.microservices.yml stop konga kong kong-migrations kong-database

# 2. Remove old database (WARNING: Deletes Kong data!)
docker-compose -f docker-compose.microservices.yml rm -f kong-database
docker volume rm microservices_kong_data

# 3. Start PostgreSQL 13
docker-compose -f docker-compose.microservices.yml up -d kong-database
sleep 15

# 4. Run Kong migrations
docker-compose -f docker-compose.microservices.yml up -d kong-migrations
sleep 10

# 5. Start Kong
docker-compose -f docker-compose.microservices.yml up -d kong
sleep 15

# 6. Start Konga
docker-compose -f docker-compose.microservices.yml up -d konga
sleep 20

# 7. Verify
./verify-konga.sh
```

### First-Time Konga Setup

1. Open `http://YOUR_SERVER_IP:1337` in browser
2. **Create Admin Account:**
   - Username: `admin`
   - Email: `admin@yourdomain.com`
   - Password: (choose strong password)
3. **Login** with credentials
4. **Add Kong Connection:**
   - Click "Connections" → "New Connection"
   - Name: `Kong Gateway`
   - Kong Admin URL: `http://kong-gateway:8444`
   - Click "Create Connection"
   - Click "Activate"
5. **View Services:**
   - Click "Services" - see all 12 microservices
   - Click "Routes" - see all API routes

---

## 🔧 SOLUTION 2: Use Kong Admin API (No UI Needed)

If Konga still has issues, Kong Admin API provides full functionality:

### View All Services
```bash
curl -s http://localhost:8444/services | jq
```

### View All Routes
```bash
curl -s http://localhost:8444/routes | jq
```

### View Specific Service
```bash
curl -s http://localhost:8444/services/ticket-service | jq
```

### Add New Service
```bash
curl -X POST http://localhost:8444/services \
  --data name=my-service \
  --data url=http://my-service:8080
```

### Add Route to Service
```bash
curl -X POST http://localhost:8444/services/my-service/routes \
  --data 'paths[]=/api/v1/myservice' \
  --data name=my-service-route \
  --data strip_path=false
```

### Enable CORS Plugin
```bash
curl -X POST http://localhost:8444/plugins \
  --data name=cors \
  --data 'config.origins=*' \
  --data 'config.methods=GET,POST,PUT,DELETE,PATCH,OPTIONS'
```

### Delete Service
```bash
curl -X DELETE http://localhost:8444/services/my-service
```

---

## 🔍 Troubleshooting

### Issue 1: Konga shows "Cannot connect to Kong Admin API"

**Solution:** Use container name, not localhost
- ❌ Wrong: `http://localhost:8444`
- ✅ Correct: `http://kong-gateway:8444`

### Issue 2: Konga container keeps restarting

**Check logs:**
```bash
docker logs konga-ui --tail 50
```

**Common causes:**
1. Database not ready - wait 30 seconds and try again
2. PostgreSQL 15 incompatibility - apply Solution 1
3. Memory issues - increase Docker memory limit

### Issue 3: Port 1337 not accessible from remote

**Open firewall:**
```bash
# CentOS/RHEL/Rocky
sudo firewall-cmd --add-port=1337/tcp --permanent
sudo firewall-cmd --reload

# Ubuntu/Debian
sudo ufw allow 1337/tcp
sudo ufw reload
```

### Issue 4: "Konga database doesn't exist"

**Create database manually:**
```bash
docker exec kong-database psql -U kong -c "CREATE DATABASE konga;"
docker-compose -f docker-compose.microservices.yml restart konga
```

---

## ✅ Verification Checklist

Run `./verify-konga.sh` to check:

- [ ] Kong Database running (PostgreSQL 13)
- [ ] Kong Gateway accessible on 8444
- [ ] Konga UI accessible on 1337
- [ ] Konga database exists
- [ ] No errors in Konga logs

---

## 📚 Additional Resources

- **Konga Docs:** https://github.com/pantsel/konga
- **Kong Docs:** https://docs.konghq.com/
- **Kong Admin API:** https://docs.konghq.com/gateway/latest/admin-api/

---

## 🎯 Summary

**Best Solution:** Downgrade Kong PostgreSQL to version 13
**Alternative:** Use Kong Admin API via curl/Postman
**Access:** http://YOUR_SERVER_IP:1337 (after fix)

**Created:** $(date)
**Status:** Ready to apply

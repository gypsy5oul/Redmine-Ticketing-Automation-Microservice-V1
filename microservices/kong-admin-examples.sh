#!/bin/bash
# Kong Admin API - Complete Management Without Konga UI

KONG_ADMIN="http://localhost:8444"

echo "=========================================="
echo "Kong Admin API - Management Commands"
echo "=========================================="
echo ""

echo "1. CHECK KONG STATUS"
echo "curl -s $KONG_ADMIN/status | jq"
echo ""

echo "2. LIST ALL SERVICES"
echo "curl -s $KONG_ADMIN/services | jq '.data[] | {name, url, port}'"
echo ""

echo "3. LIST ALL ROUTES"
echo "curl -s $KONG_ADMIN/routes | jq '.data[] | {name, paths, service: .service.name}'"
echo ""

echo "4. LIST ALL PLUGINS"
echo "curl -s $KONG_ADMIN/plugins | jq '.data[] | {name, enabled}'"
echo ""

echo "5. VIEW SPECIFIC SERVICE (Example: ticket-service)"
echo "curl -s $KONG_ADMIN/services/ticket-service | jq"
echo ""

echo "6. VIEW SERVICE ROUTES"
echo "curl -s $KONG_ADMIN/services/ticket-service/routes | jq"
echo ""

echo "7. ADD NEW SERVICE"
echo "curl -X POST $KONG_ADMIN/services \\"
echo "  --data name=my-service \\"
echo "  --data url=http://my-service:8080"
echo ""

echo "8. ADD ROUTE TO SERVICE"
echo "curl -X POST $KONG_ADMIN/services/my-service/routes \\"
echo "  --data 'paths[]=/api/v1/myservice' \\"
echo "  --data name=my-service-route"
echo ""

echo "9. ENABLE CORS PLUGIN"
echo "curl -X POST $KONG_ADMIN/plugins \\"
echo "  --data name=cors \\"
echo "  --data 'config.origins=*' \\"
echo "  --data 'config.methods=GET,POST,PUT,DELETE,PATCH,OPTIONS'"
echo ""

echo "10. DELETE SERVICE"
echo "curl -X DELETE $KONG_ADMIN/services/my-service"
echo ""

echo "=========================================="
echo "Run any command above to manage Kong!"
echo "=========================================="

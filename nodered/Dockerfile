FROM nodered/node-red:4.0.9
# Classic Node-RED dashboard (charts, tables, forms) at http://localhost:1880/ui
RUN npm install --no-audit --no-fund --omit=dev node-red-dashboard@3.6.6
COPY flows.json /data/flows.json

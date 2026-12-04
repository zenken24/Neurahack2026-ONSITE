# Skeleton: Vite dev server with /api proxied to the api service. T13 may swap this for a static build behind nginx.
FROM node:20-alpine
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
EXPOSE 5173
CMD ["npx", "vite", "--host", "0.0.0.0", "--port", "5173"]

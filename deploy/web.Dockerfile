# Production build served by `vite preview` (same /api proxy as dev; API_TARGET points at the api service).
FROM node:20-alpine
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN chmod -R a+rX /web && npx vite build
EXPOSE 5173
CMD ["npx", "vite", "preview", "--host", "0.0.0.0", "--port", "5173", "--strictPort"]

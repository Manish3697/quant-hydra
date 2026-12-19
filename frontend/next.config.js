/** @type {import('next').NextConfig} */
const apiTarget = (process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '');

const nextConfig = {
  httpAgentOptions: { keepAlive: true },
  async rewrites() {
    return [
      {
        source: '/api/:path*',
        destination: `${apiTarget}/api/:path*`,
      },
    ];
  },
  experimental: {
    // 3-minute proxy timeout for heavy backtest / pruning-matrix calls
    proxyTimeout: 180_000,
  },
};

module.exports = nextConfig;

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        jarvis: {
          bg: '#000000',
          // Gold belongs to the neural core only
          gold: '#ffb545',
          ember: '#ff8c1a',
          // Cyan is the HUD chrome, as in the films
          cyan: '#00d4ff',
          bright: '#7fe9ff',
          deep: '#0d7377',
          panel: 'rgba(0, 212, 255, 0.05)',
          edge: 'rgba(0, 212, 255, 0.26)',
        },
      },
      fontFamily: {
        orbitron: ['Orbitron', 'sans-serif'],
        mono: ['Share Tech Mono', 'monospace'],
        body: ['Rajdhani', 'sans-serif'],
      },
      boxShadow: {
        glow: '0 0 20px rgba(255, 181, 69, 0.3)',
        'glow-lg': '0 0 40px rgba(255, 181, 69, 0.4)',
        'glow-cyan': '0 0 20px rgba(0, 212, 255, 0.3)',
      },
    },
  },
  plugins: [],
};

/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        sidebar: {
          bg: '#202123',
          hover: '#2A2B32',
          border: '#4D4D4F',
        },
        chat: {
          bg: '#343541',
          user: '#343541',
          assistant: '#444654',
        },
      },
    },
  },
  plugins: [],
}

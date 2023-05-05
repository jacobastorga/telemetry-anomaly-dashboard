export default {
  testEnvironment: "jsdom",
  testMatch: ["<rootDir>/tests/**/*.test.{ts,tsx}"],
  setupFilesAfterEnv: ["<rootDir>/tests/setup.ts"],
  transform: {
    "^.+\\.tsx?$": ["ts-jest", { tsconfig: { module: "CommonJS", moduleResolution: "node10", ignoreDeprecations: "5.0", jsx: "react-jsx" } }],
  },
  moduleNameMapper: { "\\.css$": "<rootDir>/tests/style-stub.cjs" },
};

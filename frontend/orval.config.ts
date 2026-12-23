import { defineConfig } from 'orval'

// Types + Vue Query composables generated from the backend's committed OpenAPI schema.
// Regenerate with `pnpm api:gen` (or `just api`) whenever backend/openapi.yaml changes.
export default defineConfig({
  xcmdb: {
    input: { target: '../backend/openapi.yaml' },
    output: {
      mode: 'tags-split',
      target: 'src/api/generated/endpoints',
      schemas: 'src/api/generated/model',
      client: 'vue-query',
      httpClient: 'axios',
      clean: true,
      override: {
        mutator: { path: 'src/api/http.ts', name: 'http' },
        query: { signal: true },
      },
    },
  },
})

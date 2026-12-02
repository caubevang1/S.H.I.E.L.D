# Third-Party Notices — TrustPay-Frontend

## Upstream Base Template

- **Repository:** https://github.com/abderrahimghazali/shadcn-fintech
- **Upstream Commit SHA:** `a905058c75a840896d27a16991f2e7cc1ca06f3f`
- **License:** MIT License
- **Inspection Date:** 25/11/2026 (UTC+7)
- **Supply Chain Verification:**
  - Inspected `package.json` (`scripts` contains only `dev`, `build`, `start`, `lint`; zero `preinstall`/`postinstall` lifecycle scripts).
  - Verified zero Clerk auth packages, removed template `(auth)` pages, removed `crypto`/`investments`/`cards`/`budgets`/`three-globe` pages & components, and removed template mock seed/send logic.

### MIT License (Upstream Template)

```text
MIT License

Copyright (c) 2026 Abderrahim Ghazali

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Runtime & UI Dependencies

- Next.js, React, React DOM (MIT)
- shadcn/ui primitives & `@base-ui/react` (MIT)
- Tailwind CSS v4, `class-variance-authority`, `clsx`, `tailwind-merge`, `tw-animate-css` (MIT / Apache-2.0)
- Lucide React (ISC)
- Recharts (MIT)
- TanStack Query (`@tanstack/react-query`), React Hook Form, Zod, `@hookform/resolvers` (MIT)
- `next-themes`, `date-fns` (MIT)

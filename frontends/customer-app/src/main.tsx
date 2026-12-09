import React from 'react';
import ReactDOM from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { DevAuthProvider } from '@python-ee/frontend-kit';
import './styles.css';
import { App } from './App';
import { ApiClientProvider } from './api/context';
import { CartProvider } from './cart/CartContext';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 30_000 },
  },
});

const root = document.getElementById('root');
if (!root) throw new Error('#root not found');

ReactDOM.createRoot(root).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <DevAuthProvider
        defaultIdentity={{
          userId: '22222222-2222-4222-8222-222222222222',
          role: 'customer',
          tenantId: 'tenant-1',
        }}
      >
        <ApiClientProvider>
          <CartProvider>
            <App />
          </CartProvider>
        </ApiClientProvider>
      </DevAuthProvider>
    </QueryClientProvider>
  </React.StrictMode>,
);

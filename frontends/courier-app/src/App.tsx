import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { DeliveryPage } from './pages/DeliveryPage';
import { DeliveriesPage } from './pages/DeliveriesPage';

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route path="/" element={<DeliveriesPage />} />
          <Route path="/deliveries/:deliveryId" element={<DeliveryPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

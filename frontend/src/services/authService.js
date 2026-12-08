import api from './api';

export const authService = {
  async register(userData) {
    const response = await api.post('/auth/register/', userData);
    return response.data;
  },

  async verifyOtp(payload) {
    const response = await api.post('/auth/verify-otp/', payload);
    return response.data;
  },

  async resendOtp(payload) {
    const response = await api.post('/auth/resend-otp/', payload);
    return response.data;
  },

  async login(credentials) {
    const response = await api.post('/auth/login/', credentials);
    return response.data;
  },

  async forgotPassword(payload) {
    const response = await api.post('/auth/forgot-password/', payload);
    return response.data;
  },

  async verifyResetOtp(payload) {
    const response = await api.post('/auth/verify-reset-otp/', payload);
    return response.data;
  },

  async resetPassword(payload) {
    const response = await api.post('/auth/reset-password/', payload);
    return response.data;
  },

  async logout(refreshToken, accessToken = null) {
    try {
      if (refreshToken) {
        const config = accessToken
          ? { headers: { Authorization: `Bearer ${accessToken}` } }
          : {};
        await api.post('/auth/logout/', { refresh: refreshToken }, config);
      }
    } catch (err) {
      console.warn('Logout endpoint call failed, proceeding with local cleanup', err);
    }
  },

  async getCurrentUser() {
    const response = await api.get('/auth/me/');
    return response.data;
  },
};

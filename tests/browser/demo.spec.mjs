import { test, expect } from '@playwright/test';

test.describe('Demo requirements REQ-DEMO-001..003', () => {
  test('REQ-DEMO-001: login page exposes accessible fields', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'STLC Demo Login' })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Email' })).toBeVisible();
    await expect(page.getByLabel('Password')).toHaveAttribute('type', 'password');
    await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible();
  });

  test('REQ-DEMO-002: valid login confirms success', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('textbox', { name: 'Email' }).fill('demo@example.test');
    await page.getByLabel('Password').fill('safe-demo-password');
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByRole('status')).toHaveText('Signed in');
  });

  test('REQ-DEMO-003: invalid password is rejected', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('textbox', { name: 'Email' }).fill('demo@example.test');
    await page.getByLabel('Password').fill('invalid-demo-password');
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByRole('status')).toHaveText('Login failed');
  });

  test('REQ-DEMO-003: API rejects invalid credentials', async ({ request }) => {
    const response = await request.post('/api/login', {data: {email: 'demo@example.test', password: 'invalid-demo-password'}});
    expect(response.status()).toBe(401);
    expect(await response.json()).toEqual({error: 'invalid_credentials'});
  });

  test('REQ-DEMO-001: backend health endpoint responds', async ({ request }) => {
    const response = await request.get('/api/health');
    expect(response.status()).toBe(200);
    expect(await response.json()).toEqual({status: 'ok'});
  });
});

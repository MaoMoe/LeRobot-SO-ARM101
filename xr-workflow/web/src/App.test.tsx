import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('App', () => {
  it('renders dashboard title', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        const payload =
          url === '/api/system/status'
            ? {
                project_root: '/home/xrrobot/xrwork/lerobot',
                env_path: '/home/xrrobot/xrwork/lerobot/.venv',
                data_root: '/home/xrrobot/xrwork/lerobot/data',
                output_root: '/home/xrrobot/xrwork/lerobot/outputs',
                python_version: '3.12.0',
                cuda_available: true,
                gpu_name: 'RTX 4080',
                runtime_env_file: '/home/xrrobot/xrwork/lerobot/.runtime/current_device_env.sh',
                tty_devices: ['/dev/ttyUSB0', '/dev/ttyUSB1'],
                video_devices: ['/dev/video0'],
              }
            : []

        return new Response(JSON.stringify(payload), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }),
    )

    render(<App />)
    expect(await screen.findByRole('heading', { name: 'XR SO101 Console' })).toBeInTheDocument()
    const runtimeEnvLabel = await screen.findByText('配置文件')
    expect(runtimeEnvLabel.parentElement).toHaveTextContent('.runtime/current_device_env.sh')
  })
})

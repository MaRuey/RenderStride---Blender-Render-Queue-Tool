# RenderStride quick guide

[繁體中文](WIFI.zh-TW.md) · [Installation](README.md#quick-start) · Network 1.3.0 Alpha 3

## Render on one computer

1. Click **+ Add task**. Choose a saved `.blend` file and a new output folder.
2. Set frames 1 through 3 and click **Save task**.
3. Leave the start time blank and click **Start queue**. Check the output folder for three images.

## Connect two computers

**A is the computer you control. B is the computer that will help render. Start on B.** Use the same version on a trusted local network. Test a local render on each computer first. B needs `cryptography`.

On both computers, open **Network → Connection settings** in the upper right. Use the top half of the settings window on B and the bottom half on A.

### 1. On B, start the worker

| Field | First-time setting |
| --- | --- |
| Listen IP | Select B’s local IPv4 address, for example `192.168.1.23` |
| Port | Keep `47921` |
| Allow remote control | Leave unchecked |
| Shared root | Leave blank |

Click **Start worker** and confirm. When the button changes to **Stop worker**, B is listening. Click **Copy key** and send the key privately to A. It pairs one device and expires after ten minutes.

### 2. On A, connect to B

1. Click **Find Wi-Fi devices** and select B from the adjacent dropdown.
2. Check **Worker IP:Port**. If B’s address is `192.168.1.23`, enter **`192.168.1.23:47921`**. You can type it manually if discovery fails. Use B’s actual address. The default `127.0.0.1` only reaches the same computer.
3. Paste B’s key into **Pairing key** and click **Connection**.

### 3. Approve on B and check A

On B, verify that A requested the connection and approve it. On A, close Connection settings. Look for B’s name and **Online** in the network console.

**Adding a third computer?** Repeat step 1 on C, use C’s address and new key in step 2 on A, then approve on C. Keep B connected. Use the top dropdown on A to switch between B and C.

## Assign work

Select a job in A’s local queue. For the first test, use a dedicated folder containing only the project and assets you want to share.

| Goal | On A |
| --- | --- |
| Render a project on B only | Select B in the top dropdown and click **Send project**. Skip the original on A to avoid rendering it twice. |
| Render one animation on A, B and C | Stop the queue, select a fresh job and click **Split frames**. All paired receivers participate. |

1. Choose the folder containing the `.blend` and its assets. Check the recipients, frame ranges and files, then click **Send files**.
2. On B and C, review each incoming job. Receive-only mode skips it by default. Right-click the job in the local queue and choose **Skip / unskip** to enable it.
3. Click **Start queue** on each participating computer. When splitting frames, leave the original job skipped on A. Run the new local segment.

For frames 1–9, A renders 1–3, B renders 4–6 and C renders 7–9. Collect the outputs separately. If a transfer stops, check all queues before sending missing ranges again.

## Troubleshooting

- **Unsure of B’s IP?** Run `ipconfig` in Windows Command Prompt on B. Find the IPv4 address under the active Wi-Fi or Ethernet adapter.
- **Cannot connect?** Check that B is listening, verify the address and port, and review private-network firewall permissions. Connections use TCP 47921 by default. Discovery uses UDP 47922. Guest Wi-Fi may isolate devices. Keep the firewall on and avoid public port forwarding.
- **Key expired or rejected?** On B, click **Stop worker → Start worker** and copy a new key.
- **Online but idle?** Unskip the job on the receiver and click **Start queue**. Accept only trusted projects. When finished, click **Stop worker** to close the connection. Active renders continue.

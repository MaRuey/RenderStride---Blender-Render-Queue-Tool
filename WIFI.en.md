# RenderStride quick guide

> **Before dispatch:** In Blender use **File → External Data → Pack Resources**, then save the `.blend`. Make external caches and videos available separately on each worker. RenderStride sends only .blend files; it does not pack Blender resources automatically.

[繁體中文](WIFI.zh-TW.md) · [Installation](README.md#quick-start) · Network 1.8.0

## Drag & Drop

In **Overview → Board**, drop a `.blend` file into **Waiting** → **Save task** → **Start queue**.

For multiple jobs, drop a folder into **Waiting**, select the projects and click **Add to queue**. Drop into **Skipped** to keep jobs on hold.

## Render on one computer

1. Click **+ Add task**. Choose a saved `.blend` file and a new output folder.
2. Set frames 1 through 3 and click **Save task**.
3. Leave the start time blank and click **Start queue**. Check the output folder for three images.

## Connect two computers (Experimental)

**A is the computer you control. B is the computer that will help render. Start on B.** Use the same version on a trusted local network. Test a local render on each computer first. B needs `cryptography`.

On both computers, open **Network → Connection settings** in the upper right. Use only the section for your role.

### Reverse connection

If only B can reach A, use 1.8.0 on both computers. On B select B’s local IP, enter A’s private IPv4 in Controller IP for reverse connection, start the worker and copy pairing info. On A paste it, select that same Controller IP and click **Connect**. Approve on B. Use a distinct port per reverse worker. Stop B before disconnecting A.

Allow inbound TCP on A’s private network for the chosen port (default 47921). This requires a reachable route from B to A. Do not forward the port to the internet.

### Direct connection (leave reverse IP blank)

| Step | Computer | Action |
| --- | --- | --- |
| 1 | **B · Receiver** | In the upper section, choose B’s local IPv4 address, e.g. `192.168.1.23`. Keep port `47921`, leave remote control unchecked and Shared root blank. |
| 2 | **B · Receiver** | Click **Start worker**, confirm, then **Copy pairing info**. Send it privately to A. |
| 3 | **A · Controller** | In the lower section, paste the entire code into **Pairing info**. Leave Manual IP:Port blank. Click **Connect**. |
| 4 | **B · Receiver** | Verify the request came from A and approve it. On A, close settings and check for B’s name and **Online**. |

The code includes the address, port and key. It pairs one device and expires after ten minutes. Keep it private. The address `127.0.0.1` only works on the same computer.

**Adding C?** Repeat the steps with C in B’s place. Keep B connected. Use the top dropdown on A to switch receivers.

## Assign work

Right-click one or more local jobs in Board or Task list, choose **Dispatch to computer…**, verify the name and address and click **Send selected tasks**. The original local tasks remain unchanged.

Alternatively, use **Send project** to select one file or browse a folder. Check the desired .blend files and frame ranges. Each creates a separate remote job. Include subfolders explicitly. Textures, frames, caches and backups are excluded.

On B select **Receive folder** before starting. The app remembers the folder after startup. The default is `%LOCALAPPDATA%\BlenderRenderQueuePersonal\network`. Each job has `jobs\<ID>\source` for the .blend and `jobs\<ID>\output` for results. Transfers are cached under files. Existing files stay in place.

Leave **Shared root** blank unless using **Assign path**. If A and B already have the same project tree, specify the corresponding root on each computer. Only relative paths and job settings are sent.

| Goal | On A |
| --- | --- |
| Render a project on B only | Select B in the top dropdown and click **Send project**. Skip the original on A to avoid rendering it twice. |
| Render one animation on A, B and C | Stop the queue, select a fresh job and click **Split frames**. All paired receivers participate. |

1. Check the recipients, frame ranges and files, then click **Send files**.
2. On B and C, review each incoming job. Receive-only mode skips it by default. Right-click the job in the local queue and choose **Skip / unskip** to enable it.
3. Click **Start queue** on each participating computer. When splitting frames, leave the original job skipped on A. Run the new local segment.

For frames 1–9, A renders 1–3, B renders 4–6 and C renders 7–9. Collect the outputs separately. If a transfer stops, check all queues before sending missing ranges again.

## Troubleshooting

- **Unsure of B’s IP?** Run `ipconfig` in Windows Command Prompt on B. Find the IPv4 address under the active Wi-Fi or Ethernet adapter.
- **Cannot connect?** Check that B is listening, verify the address and port, and review private-network firewall permissions. Connections use TCP 47921 by default. Guest Wi-Fi may isolate devices. Keep the firewall on and avoid public port forwarding.
- **Key expired or rejected?** On B, click **Stop worker → Start worker** and copy fresh pairing info.
- **Online but idle?** Unskip the job on the receiver and click **Start queue**. Accept only trusted projects. When finished, click **Stop worker** to close the connection. Active renders continue.

# RenderStride 1.9.0 · Network rendering

[繁體中文](WIFI.zh-TW.md) · [Install and test locally](README.md#quick-start)

**The controller assigns tasks. Receivers render them.** Run 1.9.0 on every computer and test frames 1–3 locally. Open **Network → Connection settings** on both computers.

## Pair a receiver

| Computer | Action |
| --- | --- |
| 1. Controller | Click **Start controller** and share the displayed IP. |
| 2. Receiver | Enter the **Controller IP** and click **Request to join**. Share the eight-digit code privately with the controller. |
| 3. Controller | Select the request, enter the code and click **Pair**. |
| 4. Receiver | Check the IP and compare the codes on both screens. Approve only if they match. Check **Connected computers** on the controller. |

Repeat steps 2–4 for each additional computer using the same IP. Codes are single-use and expire after ten minutes. Request to join again after a disconnect.

## Send and start

1. In Blender, use **File → External Data → Pack Resources**, then save. Only `.blend` files are sent. Supply external caches and videos separately.
2. Right-click a local job in **Board** or **Task list** → **Dispatch to computer…** → select the receiver. Review files and frames, then click **Send files**. Skip the local original if only the receiver should render.
3. By default, incoming jobs are skipped. On the receiver, right-click the job → **Skip / unskip** → **Start queue**. To allow remote controls, previews and downloads, enable remote management before requesting to join.

**Other options** · Without a local job, use **Send project** to choose a file or folder. Each checked file creates one job. To share an animation, stop the queue, select a fresh local job and click **Split frames**. Leave the original skipped, start each queue and collect the outputs manually.

## Storage and disconnects

- Choose **Receive folder** before joining. The default is `%LOCALAPPDATA%\BlenderRenderQueuePersonal\network`. Under `jobs\<job ID>`, `source` holds the project and `output` holds results. Changing folders leaves existing files in place.
- Already sharing a project tree? Set its root in **Advanced** on the receiver. On the controller choose **Advanced → Assign path** and select the corresponding local root to skip the upload.
- **Disconnect selected** removes one receiver. **Stop controller** disconnects all. Active renders continue locally. Rejoining starts a new session. Check the receiver queue before resending jobs.

## Troubleshooting

- **No code** · Check the controller is running and its IP is reachable from the receiver. With multiple adapters, select the correct local address. Allow TCP 47921 on the controller for the trusted LAN only. Do not forward it to the internet.
- **Wrong or expired code** · Check the selected computer. After three incorrect attempts or expiry, request to join again and use the new code.

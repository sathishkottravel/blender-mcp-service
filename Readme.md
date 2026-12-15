# Blender MCP Service + Docker

A Docker-based Blender MCP service for controlling Blender from AI clients and exporting scenes as USD files.

### Architecture

<table>
  <tr>
    <th width="50%">Communication layer (local)</th>
    <th width="50%">SceneForge frontend and backend</th>
  </tr>
  <tr>
    <td><img src="docs/system/communication_layer.svg" alt="Claude Desktop and the FastAPI chat agent reach the Blender MCP server in the container over MCP stdio (docker exec); the MCP server talks to the Blender add-on on port 9876" width="100%"></td>
    <td><img src="docs/system/frontend_backend.svg" alt="SceneForge Studio calls the SceneForge Blender Service over HTTPS with X-API-Key; the Blender service writes USD to Cloud Storage; OpenTelemetry is planned" width="100%"></td>
  </tr>
</table>

More detail in the [setup guide](docs/blender-mcp-service-setup.md).

### Claude prompts used with Blender MCP for testing

```
Create a simple low poly living room with a sofa and coffee table. 
Export the entire scene to /output/living-room.usdc. using blender
```

```
Can you render it, in a nice angle?
```

### Result

<p align="center">
  <img src="docs/living-room-render.png" alt="Living room render">
</p>

### Startup Docker

Docker Desktop needs at least 4 GB of memory (Settings → Resources).

#### Local: Blender container + Claude Desktop

1. Build the image.
   ```powershell
   docker build -t blender-mcp-service .
   ```
2. Start the container.
   ```powershell
   docker run -d --name blender-mcp-service --shm-size=512m -v "${PWD}/output:/output" blender-mcp-service
   ```
3. Wait for `Blender MCP Service (Blender Lab) started on localhost:9876`.
   ```powershell
   docker logs -f blender-mcp-service
   ```

Next: connect Claude Desktop (below), or run the chat agent on the host ([chat-agent/README.md](chat-agent/README.md)).

#### Local: all-in-one container (Blender + MCP + chat agent)

The same image that runs on Cloud Run. Only port 8080 is exposed.

1. Build both images; `Dockerfile.cloudrun` builds on the first.
   ```powershell
   docker build -t blender-mcp-service .
   docker build -f Dockerfile.cloudrun -t sceneforge-chat-agent .
   ```
2. Stop the Blender container if it's running; two Blenders need too much memory.
   ```powershell
   docker stop blender-mcp-service
   ```
3. Start the container. Use your Anthropic key and choose your own API keys.
   ```powershell
   docker run -d --name sceneforge-chat-agent -p 8080:8080 --shm-size=512m `
     -v "${PWD}/output:/output" `
     -e ANTHROPIC_API_KEY=<anthropic-key> `
     -e CLAUDE_MODEL=claude-sonnet-5-5 `
     -e API_KEYS=<key1>,<key2> `
     sceneforge-chat-agent
   ```

   Or store the environment variables in a local `.env` file and use `--env-file`:

   ```dotenv
   ANTHROPIC_API_KEY=<anthropic-key>
   CLAUDE_MODEL=claude-sonnet-5-5
   API_KEYS=<key1>,<key2>
   ```

   ```powershell
   docker run -d --name sceneforge-chat-agent -p 8080:8080 --shm-size=512m `
     -v "${PWD}/output:/output" `
     --env-file .env `
     sceneforge-chat-agent
   ```
4. Wait until it's healthy (about 15 s).
   ```powershell
   Invoke-RestMethod http://127.0.0.1:8080/health
   ```
5. Send a prompt, or open <http://127.0.0.1:8080/docs> and click **Authorize**.
   ```powershell
   Invoke-RestMethod -Method Post http://127.0.0.1:8080/chat `
     -Headers @{ "X-API-Key" = "<key1>" } -ContentType "application/json" `
     -Body '{"message": "Add a red cube and export the scene to /output/cube.usdc"}'
   ```

#### Deploy to Cloud Run

Requires the [gcloud CLI](https://cloud.google.com/sdk/docs/install), logged in with `gcloud auth login`.

1. Set your values.
   ```powershell
   $PROJECT = "<project-id>"
   $REGION  = "europe-west1"
   $REPO    = "sceneforge"
   $BUCKET  = "<project-id>-sceneforge-output"
   $IMAGE   = "$REGION-docker.pkg.dev/$PROJECT/$REPO/sceneforge-chat-agent:v1"
   gcloud config set project $PROJECT
   ```
2. Enable the APIs.
   ```powershell
   gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
   ```
3. Create the image repository and let Docker push to it.
   ```powershell
   gcloud artifacts repositories create $REPO --repository-format=docker --location=$REGION
   gcloud auth configure-docker "$REGION-docker.pkg.dev"
   ```
4. Build and push the image.
   ```powershell
   docker build -t blender-mcp-service .
   docker build -f Dockerfile.cloudrun -t $IMAGE .
   docker push $IMAGE
   ```
5. Create the output bucket.
   ```powershell
   gcloud storage buckets create "gs://$BUCKET" --location=$REGION
   ```
6. Store the secrets. Files avoid a trailing newline in the value.
   ```powershell
   Set-Content -NoNewline anthropic.txt "<anthropic-key>"
   Set-Content -NoNewline apikeys.txt "<key1>,<key2>"
   gcloud secrets create anthropic-api-key --data-file=anthropic.txt
   gcloud secrets create chat-api-keys --data-file=apikeys.txt
   Remove-Item anthropic.txt, apikeys.txt
   ```
7. Give the service's account access to the secrets and the bucket.
   ```powershell
   $NUMBER = gcloud projects describe $PROJECT --format="value(projectNumber)"
   $SA = "$NUMBER-compute@developer.gserviceaccount.com"
   gcloud secrets add-iam-policy-binding anthropic-api-key --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor
   gcloud secrets add-iam-policy-binding chat-api-keys --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor
   gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" --member="serviceAccount:$SA" --role=roles/storage.objectAdmin
   ```
8. Deploy.
   ```powershell
   gcloud run deploy sceneforge-blender --image $IMAGE --region $REGION `
     --port 8080 --cpu 2 --memory 4Gi --cpu-boost `
     --concurrency 1 --min-instances 0 --max-instances 1 --timeout 900 `
     --execution-environment gen2 `
     --set-env-vars CLAUDE_MODEL=claude-sonnet-5-5 `
     --set-secrets "ANTHROPIC_API_KEY=anthropic-api-key:latest,API_KEYS=chat-api-keys:latest" `
     --add-volume "name=output,type=cloud-storage,bucket=$BUCKET" `
     --add-volume-mount "volume=output,mount-path=/output" `
     --startup-probe "httpGet.path=/health,initialDelaySeconds=5,periodSeconds=5,failureThreshold=24" `
     --allow-unauthenticated
   ```
9. Test it. The first request after idle takes about 30 s (cold start).
   ```powershell
   $URL = gcloud run services describe sceneforge-blender --region $REGION --format="value(status.url)"
   Invoke-RestMethod "$URL/health"
   Invoke-RestMethod "$URL/tools" -Headers @{ "X-API-Key" = "<key1>" }
   gcloud storage ls "gs://$BUCKET"
   ```

To update the service, build and push a new tag (step 4), then rerun step 8 with that tag. Background and settings are in [§8 of the setup guide](docs/blender-mcp-service-setup.md#8-cloud-run-compatibility).

<!-- Community "MCP for Blender" add-on test (no longer installed in the image):
```
docker exec blender-mcp-service python3 /app/test_mcp.py --export
```
-->

### Test docker build
Test the official Blender Lab MCP server (scene info, then a USD export to `output/test.usdc`):

```
docker exec blender-mcp-service python3 /app/test_lab_mcp.py
docker exec blender-mcp-service python3 /app/test_lab_mcp.py --export
```

### Configure Claude Desktop
Claude Desktop (`claude_desktop_config.json`), runs the MCP server inside the container:

```json
{
  "mcpServers": {
    "sceneforge-blender": {
      "command": "docker",
      "args": ["exec", "-i", "blender-mcp-service", "/opt/blender-lab-mcp/bin/blender-mcp"]
    }
  }
}
```

Note: start the container and wait until `docker logs blender-mcp-service` shows
`Blender MCP Service (Blender Lab) started on localhost:9876` before opening Claude Desktop.
If Claude Desktop tried to connect earlier (container missing or still starting), it stops
retrying and keeps showing the server as failed. Fully quit Claude Desktop from the
system tray icon (closing the window is not enough) and reopen it.

With the Microsoft Store install of Claude Desktop the config file is at
`%LOCALAPPDATA%\Claude-Data\claude_<id>\claude_desktop_config.json` and the MCP logs are in
`%LOCALAPPDATA%\Packages\Claude_<id>\LocalCache\Local\Claude\logs\mcp-server-sceneforge-blender.log`.


### Useful links and information

- Blender 5.3.1 is used in docker mode
- Official blender mcp version v1.0.3 is used
- Find more information in
  - https://www.blender.org/lab/mcp-server/
  - https://aztech3d.com/en/guides/blender-official-mcp-setup/
  - https://projects.blender.org/lab/blender_mcp.git

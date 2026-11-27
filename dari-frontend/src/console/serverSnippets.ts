// A Server project's backend in each language: make the user's link token,
// exchange Link's code for their refresh token, and call a model on their
// plan. Node uses the Dari client; every other language calls the HTTP
// endpoints, so it needs nothing but an HTTP client.

export type ServerLanguage =
  | "node"
  | "python"
  | "go"
  | "ruby"
  | "php"
  | "java"
  | "csharp"
  | "curl";

export const SERVER_LANGUAGES: { value: ServerLanguage; label: string }[] = [
  { value: "node", label: "Node.js" },
  { value: "python", label: "Python" },
  { value: "go", label: "Go" },
  { value: "ruby", label: "Ruby" },
  { value: "php", label: "PHP" },
  { value: "java", label: "Java" },
  { value: "csharp", label: "C#" },
  { value: "curl", label: "cURL" },
];

// Where the browser snippet sends the link token request and the code.
const ROUTES =
  "Serve the link token at POST /api/dari/link-token and the exchange at POST /api/dari/connect, for the signed-in user.";

const SNIPPETS: Record<ServerLanguage, string> = {
  node: `import { createLinkToken, exchange, linkFetch } from "@mupt-ai/dari-gateway/link/client";

const dari = {
  gatewayUrl: process.env.DARI_GATEWAY_URL,
  clientId: process.env.DARI_CLIENT_ID,
  clientSecret: process.env.DARI_CLIENT_SECRET,
};

// A link token for the signed-in user; the browser opens Link with it.
app.post("/api/dari/link-token", async (req, res) => {
  const { linkToken } = await createLinkToken({ ...dari, plans: "supported" });
  res.json({ linkToken });
});

// Trade Link's code for the user's refresh token. Save it with the user.
app.post("/api/dari/connect", async (req, res) => {
  const { refreshToken } = await exchange({ ...dari, code: req.body.code });
  res.status(204).end();
});

// Call a model on the user's plan. linkFetch refreshes the access token.
const fetchDari = linkFetch({ ...dari, refreshToken });
const response = await fetchDari("/v1/chat/completions", {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify({ model: "dari/routing", messages: [{ role: "user", content: "Hi" }] }),
});`,

  python: `# ${ROUTES}
import os

import requests

GATEWAY = os.environ["DARI_GATEWAY_URL"]
CLIENT = (os.environ["DARI_CLIENT_ID"], os.environ["DARI_CLIENT_SECRET"])


def create_link_token() -> str:
    """A link token for the signed-in user; the browser opens Link with it."""
    body = {"client_id": CLIENT[0], "secret": CLIENT[1], "plans": "supported"}
    return _post("/v1/link/link_token/create", json=body)["link_token"]


def exchange(code: str) -> str:
    """Trade Link's code for the user's refresh token. Save it with the user."""
    return _token(grant_type="authorization_code", code=code)["refresh_token"]


def chat(refresh_token: str, prompt: str) -> dict:
    """Call a model on the user's plan. Reuse the access token until expires_in runs low."""
    access = _token(grant_type="refresh_token", refresh_token=refresh_token)["access_token"]
    return _post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {access}"},
        json={"model": "dari/routing", "messages": [{"role": "user", "content": prompt}]},
    )


def _token(**form: str) -> dict:
    return _post("/v1/link/token", auth=CLIENT, data=form)


def _post(path: str, **kwargs) -> dict:
    response = requests.post(f"{GATEWAY}{path}", timeout=60, **kwargs)
    response.raise_for_status()
    return response.json()`,

  go: `// ${ROUTES}
package dari

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"strings"
)

var (
	gateway      = os.Getenv("DARI_GATEWAY_URL")
	clientID     = os.Getenv("DARI_CLIENT_ID")
	clientSecret = os.Getenv("DARI_CLIENT_SECRET")
)

// CreateLinkToken makes a link token for the signed-in user; the browser opens Link with it.
func CreateLinkToken() (string, error) {
	var out struct {
		LinkToken string \`json:"link_token"\`
	}
	body := map[string]string{"client_id": clientID, "secret": clientSecret, "plans": "supported"}
	err := postJSON("/v1/link/link_token/create", "", body, &out)
	return out.LinkToken, err
}

// Exchange trades Link's code for the user's refresh token. Save it with the user.
func Exchange(code string) (string, error) {
	t, err := token(url.Values{"grant_type": {"authorization_code"}, "code": {code}})
	return t.RefreshToken, err
}

// Chat calls a model on the user's plan. Reuse the access token until expires_in runs low.
func Chat(refreshToken, prompt string) (map[string]any, error) {
	t, err := token(url.Values{"grant_type": {"refresh_token"}, "refresh_token": {refreshToken}})
	if err != nil {
		return nil, err
	}
	var out map[string]any
	err = postJSON("/v1/chat/completions", t.AccessToken, map[string]any{
		"model":    "dari/routing",
		"messages": []map[string]string{{"role": "user", "content": prompt}},
	}, &out)
	return out, err
}

type tokens struct {
	AccessToken  string \`json:"access_token"\`
	RefreshToken string \`json:"refresh_token"\`
}

func token(form url.Values) (tokens, error) {
	var t tokens
	req, err := http.NewRequest("POST", gateway+"/v1/link/token", strings.NewReader(form.Encode()))
	if err != nil {
		return t, err
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.SetBasicAuth(clientID, clientSecret)
	return t, do(req, &t)
}

func postJSON(path, bearer string, body, out any) error {
	b, err := json.Marshal(body)
	if err != nil {
		return err
	}
	req, err := http.NewRequest("POST", gateway+path, bytes.NewReader(b))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	if bearer != "" {
		req.Header.Set("Authorization", "Bearer "+bearer)
	}
	return do(req, out)
}

func do(req *http.Request, out any) error {
	res, err := http.DefaultClient.Do(req)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	if res.StatusCode >= 300 {
		return fmt.Errorf("dari: %s", res.Status)
	}
	return json.NewDecoder(res.Body).Decode(out)
}`,

  ruby: `# ${ROUTES}
require "json"
require "net/http"

GATEWAY = ENV.fetch("DARI_GATEWAY_URL")
CLIENT_ID = ENV.fetch("DARI_CLIENT_ID")
CLIENT_SECRET = ENV.fetch("DARI_CLIENT_SECRET")
BASIC = "Basic #{["#{CLIENT_ID}:#{CLIENT_SECRET}"].pack("m0")}"

# A link token for the signed-in user; the browser opens Link with it.
def create_link_token
  body = { client_id: CLIENT_ID, secret: CLIENT_SECRET, plans: "supported" }
  dari_post("/v1/link/link_token/create", body.to_json, "Content-Type" => "application/json")["link_token"]
end

# Trade Link's code for the user's refresh token. Save it with the user.
def exchange(code)
  token(grant_type: "authorization_code", code: code)["refresh_token"]
end

# Call a model on the user's plan. Reuse the access token until expires_in runs low.
def chat(refresh_token, prompt)
  access = token(grant_type: "refresh_token", refresh_token: refresh_token)["access_token"]
  body = { model: "dari/routing", messages: [{ role: "user", content: prompt }] }
  dari_post("/v1/chat/completions", body.to_json,
            "Authorization" => "Bearer #{access}", "Content-Type" => "application/json")
end

def token(form)
  dari_post("/v1/link/token", URI.encode_www_form(form),
            "Authorization" => BASIC, "Content-Type" => "application/x-www-form-urlencoded")
end

def dari_post(path, body, headers)
  response = Net::HTTP.post(URI("#{GATEWAY}#{path}"), body, headers)
  response.value # raises unless 2xx
  JSON.parse(response.body)
end`,

  php: `<?php
// ${ROUTES}

// A link token for the signed-in user; the browser opens Link with it.
function create_link_token(): string
{
    $body = json_encode([
        'client_id' => getenv('DARI_CLIENT_ID'),
        'secret' => getenv('DARI_CLIENT_SECRET'),
        'plans' => 'supported',
    ]);
    return dari_post('/v1/link/link_token/create', $body, ['Content-Type: application/json'])['link_token'];
}

// Trade Link's code for the user's refresh token. Save it with the user.
function exchange(string $code): string
{
    return dari_token(['grant_type' => 'authorization_code', 'code' => $code])['refresh_token'];
}

// Call a model on the user's plan. Reuse the access token until expires_in runs low.
function chat(string $refreshToken, string $prompt): array
{
    $access = dari_token(['grant_type' => 'refresh_token', 'refresh_token' => $refreshToken])['access_token'];
    $body = json_encode([
        'model' => 'dari/routing',
        'messages' => [['role' => 'user', 'content' => $prompt]],
    ]);
    return dari_post('/v1/chat/completions', $body, [
        "Authorization: Bearer $access",
        'Content-Type: application/json',
    ]);
}

function dari_token(array $form): array
{
    $basic = base64_encode(getenv('DARI_CLIENT_ID') . ':' . getenv('DARI_CLIENT_SECRET'));
    return dari_post('/v1/link/token', http_build_query($form), [
        "Authorization: Basic $basic",
        'Content-Type: application/x-www-form-urlencoded',
    ]);
}

function dari_post(string $path, string $body, array $headers): array
{
    $ch = curl_init(getenv('DARI_GATEWAY_URL') . $path);
    curl_setopt_array($ch, [
        CURLOPT_POST => true,
        CURLOPT_POSTFIELDS => $body,
        CURLOPT_HTTPHEADER => $headers,
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_FAILONERROR => true,
    ]);
    $response = curl_exec($ch);
    if ($response === false) {
        throw new RuntimeException('Dari: ' . curl_error($ch));
    }
    return json_decode($response, true);
}`,

  java: `// ${ROUTES}
// JSON with Jackson (com.fasterxml.jackson.core:jackson-databind).
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

public final class Dari {
    static final String GATEWAY = System.getenv("DARI_GATEWAY_URL");
    static final String CLIENT_ID = System.getenv("DARI_CLIENT_ID");
    static final String CLIENT_SECRET = System.getenv("DARI_CLIENT_SECRET");
    static final HttpClient HTTP = HttpClient.newHttpClient();
    static final ObjectMapper JSON = new ObjectMapper();

    // A link token for the signed-in user; the browser opens Link with it.
    public static String createLinkToken() throws Exception {
        String body = JSON.writeValueAsString(
            Map.of("client_id", CLIENT_ID, "secret", CLIENT_SECRET, "plans", "supported"));
        return post("/v1/link/link_token/create", body, "application/json", null)
            .get("link_token").asText();
    }

    // Trade Link's code for the user's refresh token. Save it with the user.
    public static String exchange(String code) throws Exception {
        return token(Map.of("grant_type", "authorization_code", "code", code))
            .get("refresh_token").asText();
    }

    // Call a model on the user's plan. Reuse the access token until expires_in runs low.
    public static JsonNode chat(String refreshToken, String prompt) throws Exception {
        String access = token(Map.of("grant_type", "refresh_token", "refresh_token", refreshToken))
            .get("access_token").asText();
        String body = JSON.writeValueAsString(Map.of(
            "model", "dari/routing",
            "messages", List.of(Map.of("role", "user", "content", prompt))));
        return post("/v1/chat/completions", body, "application/json", "Bearer " + access);
    }

    static JsonNode token(Map<String, String> form) throws Exception {
        String body = form.entrySet().stream()
            .map(e -> e.getKey() + "=" + URLEncoder.encode(e.getValue(), StandardCharsets.UTF_8))
            .collect(Collectors.joining("&"));
        String basic = Base64.getEncoder().encodeToString(
            (CLIENT_ID + ":" + CLIENT_SECRET).getBytes(StandardCharsets.UTF_8));
        return post("/v1/link/token", body, "application/x-www-form-urlencoded", "Basic " + basic);
    }

    static JsonNode post(String path, String body, String type, String authorization) throws Exception {
        HttpRequest.Builder request = HttpRequest.newBuilder(URI.create(GATEWAY + path))
            .header("Content-Type", type)
            .POST(HttpRequest.BodyPublishers.ofString(body));
        if (authorization != null) request.header("Authorization", authorization);
        HttpResponse<String> response = HTTP.send(request.build(), HttpResponse.BodyHandlers.ofString());
        if (response.statusCode() >= 300) {
            throw new IllegalStateException("Dari answered " + response.statusCode() + ": " + response.body());
        }
        return JSON.readTree(response.body());
    }
}`,

  csharp: `// ${ROUTES}
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;

public static class Dari
{
    static readonly string Gateway = Environment.GetEnvironmentVariable("DARI_GATEWAY_URL")!;
    static readonly string ClientId = Environment.GetEnvironmentVariable("DARI_CLIENT_ID")!;
    static readonly string ClientSecret = Environment.GetEnvironmentVariable("DARI_CLIENT_SECRET")!;
    static readonly HttpClient Http = new();

    // A link token for the signed-in user; the browser opens Link with it.
    public static async Task<string> CreateLinkToken()
    {
        var response = await Http.PostAsJsonAsync($"{Gateway}/v1/link/link_token/create",
            new { client_id = ClientId, secret = ClientSecret, plans = "supported" });
        return (await Read(response)).GetProperty("link_token").GetString()!;
    }

    // Trade Link's code for the user's refresh token. Save it with the user.
    public static async Task<string> Exchange(string code) =>
        (await Token(new() { ["grant_type"] = "authorization_code", ["code"] = code }))
            .GetProperty("refresh_token").GetString()!;

    // Call a model on the user's plan. Reuse the access token until expires_in runs low.
    public static async Task<JsonElement> Chat(string refreshToken, string prompt)
    {
        var access = (await Token(new() { ["grant_type"] = "refresh_token", ["refresh_token"] = refreshToken }))
            .GetProperty("access_token").GetString();
        var request = new HttpRequestMessage(HttpMethod.Post, $"{Gateway}/v1/chat/completions")
        {
            Content = JsonContent.Create(new
            {
                model = "dari/routing",
                messages = new[] { new { role = "user", content = prompt } },
            }),
        };
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", access);
        return await Read(await Http.SendAsync(request));
    }

    static async Task<JsonElement> Token(Dictionary<string, string> form)
    {
        var request = new HttpRequestMessage(HttpMethod.Post, $"{Gateway}/v1/link/token")
        {
            Content = new FormUrlEncodedContent(form),
        };
        request.Headers.Authorization = new AuthenticationHeaderValue("Basic",
            Convert.ToBase64String(Encoding.UTF8.GetBytes($"{ClientId}:{ClientSecret}")));
        return await Read(await Http.SendAsync(request));
    }

    static async Task<JsonElement> Read(HttpResponseMessage response)
    {
        response.EnsureSuccessStatusCode();
        return await response.Content.ReadFromJsonAsync<JsonElement>();
    }
}`,

  curl: `# A link token for the signed-in user; the browser opens Link with it.
curl -X POST $DARI_GATEWAY_URL/v1/link/link_token/create -H "content-type: application/json" \\
  -d '{"client_id": "'$DARI_CLIENT_ID'", "secret": "'$DARI_CLIENT_SECRET'", "plans": "supported"}'

# Trade Link's code for the user's refresh token. Save it with the user.
curl -X POST $DARI_GATEWAY_URL/v1/link/token -u "$DARI_CLIENT_ID:$DARI_CLIENT_SECRET" \\
  -d grant_type=authorization_code -d code=$CODE

# An access token for the user. Reuse it until expires_in runs low.
curl -X POST $DARI_GATEWAY_URL/v1/link/token -u "$DARI_CLIENT_ID:$DARI_CLIENT_SECRET" \\
  -d grant_type=refresh_token -d refresh_token=$REFRESH_TOKEN

# Call a model on the user's plan.
curl $DARI_GATEWAY_URL/v1/chat/completions -H "Authorization: Bearer $ACCESS_TOKEN" \\
  -H "content-type: application/json" \\
  -d '{"model": "dari/routing", "messages": [{"role": "user", "content": "Hi"}]}'`,
};

export function serverSnippet(language: ServerLanguage): string {
  return SNIPPETS[language];
}

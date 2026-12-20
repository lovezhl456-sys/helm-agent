package local.modelui.core;

import com.fasterxml.jackson.databind.JsonNode;

public record Reply(int status, JsonNode data) {}

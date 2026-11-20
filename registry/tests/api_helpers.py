TEST_API_TOKEN = "secret-token"

TEST_API_CLIENTS = {
    "tabbycat": {
        "tokens": [TEST_API_TOKEN],
        "scopes": {"feedback:write", "activity:write", "results:write"},
        "source_system": "tabbycat-sda",
    },
}

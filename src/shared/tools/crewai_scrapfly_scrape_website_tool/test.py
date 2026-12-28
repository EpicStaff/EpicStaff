import main as tool

if __name__ == "__main__":
    # Ask user for required parameters
    url = input("Enter URL to scrape: ").strip()
    # The sandbox injects tool configuration values as module globals.
    tool.api_key = input("Enter Scrapfly API Key: ").strip()
    scrape_format = input("Enter format (raw, markdown, text) [markdown]: ").strip() or "markdown"

    result = tool.main(
        url=url,
        scrape_format=scrape_format
    )

    print("Scraped content:\n")
    print(result)

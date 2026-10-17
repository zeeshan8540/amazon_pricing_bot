import re
import json
import logging
from typing import Dict, Any, Tuple, List

logger = logging.getLogger("bot.parsers")

def clean_price(price_str: str) -> float:
    """Removes currency symbols and formats price string to float."""
    if not price_str:
        return 0.0
    try:
        # Select one price token. Concatenating every digit on an element can
        # silently turn two displayed prices into a different valid number.
        match = re.search(r'(?<!\d)(\d[\d,]*(?:\.\d{1,2})?)(?!\d)', str(price_str))
        return float(match.group(1).replace(',', '')) if match else 0.0
    except ValueError:
        return 0.0

def parse_base_price(html_content: str) -> float:
    if not isinstance(html_content, str):
        return 0.0
    """
    Parses the main price from HTML content using regex or common selectors.
    Used as a fallback if Selenium element lookup fails.
    """
    # Look for common price patterns, e.g., $10.99 or $1,200.00
    price_patterns = [
        r'class="[^"]*a-price[^"]*"[^>]*>\s*<span class="a-offscreen">\$([^<]+)</span>',
        r'id="priceblock_ourprice"[^>]*>\s*\$([^<]+)',
        r'id="priceblock_dealprice"[^>]*>\s*\$([^<]+)',
        r'class="[^"]*a-color-price[^"]*"[^>]*>\s*\$([^<]+)',
        r'\$([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{2}))'
    ]
    
    for pattern in price_patterns:
        matches = re.findall(pattern, html_content)
        if matches:
            price = clean_price(matches[0])
            if price > 0:
                return price
                
    return 0.0

def parse_quantity_tiers_from_table(table_html: str) -> Dict[int, float]:
    """
    Parses quantity discount tiers from a table HTML structure.
    Expected format: 
    <th> 1-4 </th> <th> 5-9 </th> <th> 10+ </th>
    <td> $10.99 </td> <td> $9.99 </td> <td> $8.99 </td>
    """
    tiers = {}
    
    # Simple regex parsing for table headers (Qtys) and table data (Prices)
    headers = re.findall(r'<th[^>]*>\s*([^<]+)\s*</th>', table_html, re.IGNORECASE)
    cells = re.findall(r'<td[^>]*>\s*([^<]+)\s*</td>', table_html, re.IGNORECASE)
    
    if not headers or not cells or len(headers) != len(cells):
        # Try finding headers/cells inside tr blocks
        tr_blocks = re.findall(r'<tr[^>]*>(.*?)</tr>', table_html, re.DOTALL | re.IGNORECASE)
        if len(tr_blocks) >= 2:
            headers = re.findall(r'<td[^>]*>\s*([^<]+)\s*</td>|<th[^>]*>\s*([^<]+)\s*</th>', tr_blocks[0], re.IGNORECASE)
            headers = [h[0] or h[1] for h in headers if h[0] or h[1]]
            cells = re.findall(r'<td[^>]*>\s*([^<]+)\s*</td>', tr_blocks[1], re.IGNORECASE)
            
    if len(headers) == len(cells):
        for header, cell in zip(headers, cells):
            header_str = header.strip()
            cell_str = cell.strip()
            
            # Extract the starting quantity (e.g. "5-9" -> 5, "10+" -> 10, "Qty 5" -> 5)
            qty_match = re.search(r'\b(\d+)\b', header_str)
            if qty_match:
                qty = int(qty_match.group(1))
                price = clean_price(cell_str)
                if price > 0:
                    tiers[qty] = price
                    
    return tiers

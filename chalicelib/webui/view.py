import json
import os
import jinja2
import boto3
from datetime import datetime, timedelta
from typing import Dict, Any, List
from chalice.app import Response
from chalicelib import file, config
from chalicelib.catalog import list_sync_regions
from chalicelib import sdk
from chalicelib.sdk import timed_lru_cache
from chalicelib.utils import build_api_endpoint
from chalicelib.log import logger
from . import bp



def get_cache_headers(type: str = 'application/json', max_age: int = 3600) -> Dict[str, str]:
    """Generate cache control headers with specified max age"""
    expires = datetime.now() + timedelta(seconds=max_age)
    return {
        'Content-Type': type,
        'Cache-Control': f'public, max-age={max_age}',
        'Expires': expires.strftime('%a, %d %b %Y %H:%M:%S GMT')        
    }


def render(templ_path: str, context: Dict[str, Any]) -> str:
    """Render a Jinja2 template
    
    Args:
        templ_path: Path to template file
        context: Template context variables
        
    Returns:
        Rendered template string
        
    Raises:
        Exception: If template rendering fails
    """
    try:
        path, filename = os.path.split(templ_path)
        return jinja2.Environment(loader=jinja2.FileSystemLoader(path or "./")).get_template(filename).render(context)
    except Exception as ex:
        logger.error(f"Template rendering failed for {templ_path}: {str(ex)}")
        raise


@timed_lru_cache(seconds=86400, maxsize=1)
def list_ec2_regions() -> List[Dict[str, str]]:
    """Regions that have instance type data (enabled in this account, plus China), with display names

    Raises:
        Exception: If region listing fails
    """
    try:
        region_names = config.load_config('regions')
        regions = list_sync_regions(boto3.session.Session())
        return [{'code': r, 'name': region_names.get(r)} for r in regions]
    except Exception as ex:
        logger.error(f"Failed to list EC2 regions: {str(ex)}")
        raise


@bp.route('/', methods=['GET'])
def index() -> Response:
    """EC2 QuickLook homepage
    
    Returns:
        Response with rendered HTML or error page
    """
    try:
        query = bp.current_request.query_params
        #set default region: us-east-1
        region = (query or {}).get('region', 'us-east-1')
        
        context = {
            'region': region,
            'volumeLimits': json.dumps(sdk.VOLUME_SIZE_LIMITS_GIB),
            'multiAzTypes': json.dumps(sdk.MULTI_AZ_VOLUME_TYPES),
            'volumeTypes': json.dumps(sdk.VOLUME_TYPE_INFO),
            'apiDocsUrl': build_api_endpoint(bp.current_app.current_request, "api/docs"),
            'version': bp.current_app.version['version']
        }

        return Response(
            body=render('chalicelib/webui/main.html', context),
            status_code=200, 
            headers={"Content-Type": "text/html"}
        )
    except Exception as ex:
        logger.error(f"Homepage rendering failed: {str(ex)}")
        return Response(
            body="Internal server error",
            status_code=500,
            headers={"Content-Type": "text/html"}
        )


@bp.route('/detail', methods=['GET'])
def detail() -> Response:
    """EC2 instance detail page
    
    Returns:
        Response with rendered HTML or error page
    """
    try:
        query = bp.current_request.query_params
        #set default region: us-east-1
        region = (query or {}).get('region', 'us-east-1')
        instance_type = (query or {}).get('type', 'm5.xlarge')
        
        logger.debug(f"Processing detail page for region: {region}, instance: {instance_type}")

        #api docs url
        apiDocsUrl = build_api_endpoint(
            current_request=bp.current_app.current_request, 
            request_path="api/docs"
        )


        context = {
            'region': region,
            'instance_type': instance_type,
            'apiDocsUrl': apiDocsUrl,
            'version': bp.current_app.version['version']
        }

        return Response(
            body=render('chalicelib/webui/detail.html', context),
            status_code=200, 
            headers={"Content-Type": "text/html"}
        )
    except Exception as ex:
        logger.error(f"Detail page rendering failed: {str(ex)}")
        return Response(
            body="Internal server error",
            status_code=500,
            headers={"Content-Type": "text/html"}
        )


@bp.route("/css/{file_name}", methods=["GET"])
def get_main_css(file_name: str) -> Response:
    """Get Web CSS Endpoint
    
    Args:
        file_name: Name of CSS file without extension
        
    Returns:
        Response with CSS content or error page
    """
    css_file = file_name + '.css'
    try:
        content = file.get_static_file(file_name=css_file)
        return Response(
            body=content, 
            status_code=200,
            headers=get_cache_headers(type="text/css", max_age=86400) # Cache for 24 hours
        )
    except Exception as ex:
        logger.error(f"Failed to get CSS file {css_file}: {str(ex)}")
        return Response(
            body=f"Failed request: {css_file}. {ex}",
            status_code=404,
            headers={"Content-Type": "text/html"},
        )


@bp.route("/js/{file_path}", methods=["GET"])
def get_optimized_js(file_path: str) -> Response:
    """Serve JavaScript unchanged, including the pinned Vue global build."""
    js_file = file_path + '.js'
    try:
        content = file.get_static_file(file_name=js_file)

        return Response(
            body=content, 
            status_code=200,
            headers={
                "Content-Type": "application/javascript; charset=utf-8",
                "Cache-Control": "public, max-age=31536000, immutable" if file_path == "vue-3.5.24.global.prod" else "no-cache"
            },
        )
    except Exception as ex:
        logger.error(f"Failed to get JS file {js_file}: {str(ex)}")
        return Response(
            body=f"Failed request: {js_file}. {ex}",
            status_code=404,
            headers={"Content-Type": "text/html"},
        )


@bp.route("/favicon.ico", methods=["GET"])
def get_favicon() -> Response:
    """Get favicon image
    
    Returns:
        Response with SVG favicon content
    """
    icon = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="96.00025019387095" height="95.9998823165437" viewBox="0 0 96.00025019387095 95.9998823165437" fill="none"><path id="分组 1" fill-rule="evenodd" style="fill:#F48D0C" transform="translate(0 0)  rotate(0 48.00012509693548 47.99994115827185)" opacity="1" d="M81.9445 81.9371C93.8445 70.0371 98.1845 53.4371 94.9745 38.1071C89.2645 38.3771 83.6445 40.6871 79.2845 45.0471L31.3145 93.0171C48.3545 99.3171 68.2545 95.6271 81.9445 81.9371Z M50.95 16.72C55.31 12.36 57.62 6.73 57.89 1.02C42.56 -2.19 25.96 2.16 14.06 14.06C0.37 27.75 -3.32 47.65 2.98 64.69L50.95 16.72Z M14.0565 81.945C17.1465 85.025 20.5465 87.605 24.1665 89.675L76.6365 37.205C81.5565 32.275 81.5565 24.295 76.6365 19.365C71.7065 14.445 63.7265 14.445 58.7965 19.365L6.32652 71.845C8.39652 75.455 10.9765 78.855 14.0565 81.945Z " /></svg>'
    return Response(
        body=icon, 
        status_code=200,
        headers=get_cache_headers(type="image/svg+xml", max_age=604800)  # Cache for 7 days
    )
